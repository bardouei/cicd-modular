#!/usr/bin/env python3
"""Run trusted CI recipes and health-checked Compose releases on one host."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, ProxyHandler, build_opener


class Failure(RuntimeError):
    pass


NAME = re.compile(r'[a-z][a-z0-9-]{0,49}')
COMMIT = re.compile(r'[0-9a-f]{40,64}')
IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')
EMPTY = {'active': None, 'previous': None, 'pending': None, 'checked': None}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save_json(path, value):
    save_text(path, json.dumps(value, indent=2, sort_keys=True) + '\n')


def save_text(path, value):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix='.state-', delete=False) as out:
        temporary = Path(out.name)
        try:
            if path.exists():
                original = path.stat()
                current = os.fstat(out.fileno())
                if (original.st_uid, original.st_gid) != (current.st_uid, current.st_gid):
                    os.fchown(out.fileno(), original.st_uid, original.st_gid)
                os.fchmod(out.fileno(), original.st_mode & 0o777)
            out.write(value)
            out.flush()
            os.fsync(out.fileno())
            temporary.replace(path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def safe_extract(source, destination):
    with tarfile.open(source) as archive:
        members = archive.getmembers()
        for entry in members:
            name = PurePosixPath(entry.name)
            if (name.is_absolute() or '..' in name.parts or
                    not (entry.isfile() or entry.isdir()) or entry.mode & 0o7000):
                raise Failure(f'Unsupported path in Git snapshot: {entry.name}')
        archive.extractall(destination, members=members)


def inside(root, name):
    root = root.resolve()
    path = (root / name).resolve()
    if path == root or not path.is_relative_to(root):
        raise Failure(f'Path must stay inside the project workspace: {name}')
    return path


def copy_path(source, target):
    if source.is_symlink() or (source.is_dir() and any(p.is_symlink() for p in source.rglob('*'))):
        raise Failure(f'Symlinks are not supported in build artifacts: {source.name}')
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)
    else:
        shutil.copy2(source, target)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


HTTP = build_opener(ProxyHandler({}), NoRedirect())


def probe(spec, timeout):
    request = Request(spec['url'], headers=spec.get('headers', {}))
    deadline = time.monotonic() + timeout
    while True:
        try:
            try:
                response = HTTP.open(request, timeout=3)
            except HTTPError as error:
                response = error
            with response:
                marker = spec.get('contains')
                headers = spec.get('response_headers', {})
                if (response.code == spec.get('status', 200) and
                        all(response.headers.get(key) == value for key, value in headers.items())):
                    expected = spec.get('json')
                    body = response.read(65536) if marker is not None or expected is not None else b''
                    if marker is not None and marker.encode() not in body:
                        raise ValueError('Response did not contain the expected text')
                    if expected is not None:
                        actual = json.loads(body)
                        if not isinstance(actual, dict) or any(
                                k not in actual or type(actual[k]) is not type(v) or actual[k] != v
                                for k, v in expected.items()):
                            raise ValueError('Response did not match the expected JSON fields')
                    return
        except (OSError, URLError, ValueError):
            pass
        if time.monotonic() >= deadline:
            raise Failure(f'HTTP probe failed: {spec["url"]}')
        time.sleep(0.5)


class Pipeline:
    def __init__(self, name, settings, config_dir, home):
        if not NAME.fullmatch(name):
            raise Failure('Project names must contain lowercase letters, digits or hyphens')
        self.name = name
        self.settings = settings
        self.config_dir = config_dir
        self.home = home
        self.binding = settings.get('deploy', {}).get('binding', {})
        self.project = self.binding.get('project', 'cicd-' + name)
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,62}', self.project):
            raise Failure('Invalid Compose project name')
        self.root = home / name
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state_path = self.root / 'state.json'
        self.log = None

    def path(self, value):
        return (self.config_dir / Path(value).expanduser()).resolve()

    def state(self):
        return read_json(self.state_path) if self.state_path.exists() else dict(EMPTY)

    def save(self, state):
        save_json(self.state_path, state)

    @contextmanager
    def lock(self):
        with (self.home / 'pipeline.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Failure('A pipeline operation is already running') from None
            yield

    @contextmanager
    def deployment_lock(self):
        if not self.binding:
            yield
            return
        with self.path(self.binding['lock_file']).open('r+') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Failure('The existing deployment is locked by another release') from None
            yield

    def message(self, text):
        print(text, flush=True)
        if self.log:
            self.log.write(f'[{now()}] {text}\n')
            self.log.flush()

    def command(self, *args, cwd=None, timeout=120, capture=False, env=None, output=None):
        kwargs = dict(cwd=cwd, env=env, stdin=subprocess.DEVNULL, start_new_session=True)
        stream = subprocess.PIPE if capture else (output if output is not None else self.log)
        with subprocess.Popen(args, stdout=stream, stderr=subprocess.STDOUT, **kwargs) as process:
            try:
                stdout, _ = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                raise Failure(f'{args[0]} exceeded {timeout}s') from None
        result = stdout.decode(errors='replace').strip() if capture else ''
        if process.returncode:
            if capture and self.log:
                self.log.write(result + '\n')
                self.log.flush()
            detail = f': {result[:500]}' if capture and self.log is None else ''
            raise Failure(f'{args[0]} exited with status {process.returncode}{detail}')
        return result

    def git(self, *args, **kwargs):
        return self.command('git', '-C', str(self.path(self.settings['repo'])), *args, **kwargs)

    def revision(self, requested):
        ref = requested or self.settings.get('ref', 'HEAD')
        commit = self.git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}', capture=True)
        if not COMMIT.fullmatch(commit):
            raise Failure('Git did not return a commit ID')
        return commit

    @contextmanager
    def snapshot(self, commit):
        with tempfile.TemporaryDirectory(prefix='checkout-', dir=self.root) as temporary:
            root = Path(temporary)
            source = root / 'snapshot.tar'
            checkout = root / 'src'
            checkout.mkdir()
            self.git('archive', '--format=tar', '--output=' + str(source), commit)
            safe_extract(source, checkout)
            source.unlink()
            yield checkout

    def checks(self, checkout):
        spec = self.settings['verify']
        steps = spec['steps']
        if not steps or any(not isinstance(s, list) or not s or not all(isinstance(a, str) for a in s)
                            for s in steps):
            raise Failure('verify.steps must contain nonempty argument lists')
        with self.test_database(spec) as (network, database_env):
            self.execute_checks(checkout, spec, steps, network, database_env)

    @contextmanager
    def test_database(self, spec):
        fixture = spec.get('postgres')
        if not fixture:
            yield [], {}
            return
        databases = fixture['databases']
        if spec.get('executor', 'docker') != 'docker' or not databases or any(
                not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', name) for name in databases.values()):
            raise Failure('PostgreSQL fixtures require Docker and simple database names')
        name = f'{self.project}-pg-{secrets.token_hex(6)}'
        self.command('docker', 'network', 'create', name)
        password = secrets.token_hex(24)
        try:
            self.command('docker', 'run', '--detach', '--name', name, '--network', name,
                         '--memory=240m', '--memory-swap=320m',
                         '--cpus=0.5', '--tmpfs', '/var/lib/postgresql/data:size=160m',
                         '-e', 'POSTGRES_USER=ci', '-e', 'POSTGRES_DB=postgres', '-e', 'POSTGRES_PASSWORD',
                         fixture['image'], '-c', 'shared_buffers=24MB', '-c', 'max_connections=40',
                         env=dict(os.environ, POSTGRES_PASSWORD=password))
            deadline = time.monotonic() + 45
            while subprocess.run(['docker', 'exec', name, 'pg_isready', '-q', '-h', '127.0.0.1', '-U', 'ci'],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode:
                if time.monotonic() >= deadline:
                    raise Failure('Isolated PostgreSQL did not become ready')
                time.sleep(1)
            for database in sorted(set(databases.values())):
                self.command('docker', 'exec', name, 'createdb', '-U', 'ci', database)
            yield ['--network', 'container:' + name], {
                key: f'postgresql://ci:{password}@127.0.0.1:5432/{database}'
                for key, database in databases.items()
            }
        finally:
            for parts in (['container', 'rm', '-f', name], ['network', 'rm', name]):
                subprocess.run(['docker', *parts], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15)

    def execute_checks(self, checkout, spec, steps, network, database_env):
        for number, step in enumerate(steps, 1):
            self.message(f'Check {number}/{len(steps)}: {step[0]}')
            timeout = spec.get('timeout', 600)
            if spec.get('executor', 'docker') == 'host':
                env = dict(os.environ, **spec.get('env', {}))
                self.command(*step, cwd=checkout, timeout=timeout, env=env)
                continue
            if spec.get('executor', 'docker') != 'docker':
                raise Failure('Unknown verification executor')
            container = f'{self.project}-check-{secrets.token_hex(6)}'
            environment = {**spec.get('env', {}), **database_env}
            extra_env = [item for key in environment for item in ('-e', key)]
            user = ['--user', spec['user']] if spec.get('user') else []
            try:
                self.command('docker', 'run', '--rm', '--name', container,
                             '--cap-drop=ALL', '--security-opt=no-new-privileges',
                             '--pids-limit=256', f'--memory={spec.get("memory", "640m")}',
                             f'--memory-swap={spec.get("memory_swap", "768m")}',
                             f'--cpus={spec.get("cpus", 1)}',
                             '--mount', f'type=bind,src={checkout},dst=/workspace',
                             '-w', '/workspace', *network, *user, *extra_env, spec['image'], *step,
                             timeout=timeout, env=dict(os.environ, **environment))
            except Failure:
                subprocess.run(['docker', 'rm', '-f', container], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15)
                raise

    def artifact_path(self, commit):
        return self.root / 'artifacts' / (commit + '.tar.gz')

    def export_artifact(self, checkout, commit):
        spec = self.settings['artifact']
        target = self.artifact_path(commit)
        target.parent.mkdir(exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix='.package-', dir=target.parent) as temp:
            root = Path(temp)
            payload = root / 'payload'
            payload.mkdir()
            for name in spec['paths']:
                copy_path(inside(checkout, name), inside(payload, name))
            save_json(payload / 'manifest.json', {'commit': commit, 'paths': spec['paths']})
            archive_path = root / 'artifact.tar.gz'
            with tarfile.open(archive_path, 'w:gz', compresslevel=6) as archive:
                archive.add(payload, arcname='.')
            archive_path.replace(target)
        self.message(f'Verified artifact: {target} sha256:{digest(target)}')

    def import_artifact(self, checkout, commit):
        spec = self.settings['artifact']
        source = self.artifact_path(commit)
        if not source.is_file():
            raise Failure(f'No verified artifact for {commit}; expected {source}')
        with tempfile.TemporaryDirectory(prefix='.artifact-', dir=self.root) as temp:
            payload = Path(temp)
            safe_extract(source, payload)
            if read_json(payload / 'manifest.json') != {'commit': commit, 'paths': spec['paths']}:
                raise Failure('Artifact manifest does not match the requested commit and paths')
            for item in spec.get('copy_from_source', []):
                copy_path(inside(checkout, item['source']), inside(checkout, item['target']))
            for name in spec['paths']:
                copy_path(inside(payload, name), inside(checkout, name))
        self.message(f'Loaded artifact sha256:{digest(source)}')

    @contextmanager
    def build_context(self, commit, verified_checkout, spec):
        if not spec.get('context'):
            with self.snapshot(commit) as checkout:
                yield checkout, inside(checkout, spec.get('dockerfile', 'Dockerfile'))
            return
        with tempfile.TemporaryDirectory(prefix='image-', dir=self.root) as temp:
            context = Path(temp)
            for name in spec['context']:
                copy_path(inside(verified_checkout, name), inside(context, name))
            recipe = context / 'Dockerfile'
            copy_path(self.path(spec['recipe']), recipe)
            yield context, recipe

    def build(self, commit, run_id, verified_checkout):
        spec = self.settings['build']
        release = {'commit': commit, 'built_at': now(), 'manifest_sha256': self.manifest_digest()}
        if self.binding:
            targets = spec['targets']
            if set(targets) != set(self.services()):
                raise Failure('Image build targets must match the managed Compose services')
            release['images'] = {
                service: self.build_image(commit, run_id, verified_checkout, {**spec, **target}, '-' + service)
                for service, target in targets.items()
            }
        else:
            release.update(self.build_image(commit, run_id, verified_checkout, spec))
        return release

    def build_image(self, commit, run_id, verified_checkout, spec, suffix=''):
        tag = f'cicd-modular/{self.name}{suffix}:{commit[:12]}-{run_id[-8:]}'
        self.message(f'Building {tag}')
        with self.build_context(commit, verified_checkout, spec) as (checkout, dockerfile):
            if not dockerfile.is_file():
                raise Failure('The configured Dockerfile is missing')
            builder = ['--builder', spec['builder']] if spec.get('builder') else []
            self.command('docker', 'buildx', 'build', *builder, '--load', '--progress=plain',
                         '--label', f'org.opencontainers.image.revision={commit}',
                         '--tag', tag, '--file', str(dockerfile), str(checkout),
                         timeout=spec.get('timeout', 1200))
        return {'tag': tag, 'image_id': self.image_id(tag)}

    def image_id(self, tag):
        result = self.command('docker', 'image', 'inspect', '--format', '{{.Id}}', tag, capture=True)
        if not IMAGE_ID.fullmatch(result):
            raise Failure('Docker did not report an image ID')
        return result

    def manifest(self):
        return self.path(self.settings['deploy']['compose'])

    def manifests(self):
        return [self.manifest(), *(self.path(path) for path in self.binding.get('overlays', []))]

    def manifest_digest(self):
        hashes = [digest(path) for path in self.manifests()]
        return hashes[0] if len(hashes) == 1 else hashlib.sha256(''.join(hashes).encode()).hexdigest()

    def services(self):
        services = self.settings['deploy']['services']
        if not services or not all(NAME.fullmatch(s) for s in services):
            raise Failure('deploy.services must name at least one service')
        return services

    def variables(self):
        mapping = self.binding['image_variables']
        if set(mapping) != set(self.services()) or len(set(mapping.values())) != len(mapping) or not all(
                re.fullmatch(r'[A-Z][A-Z0-9_]*', name) for name in mapping.values()):
            raise Failure('Bound services must map to distinct image environment variables')
        return mapping

    def images(self, release):
        if self.binding:
            return release['images']
        return {service: release for service in self.services()}

    def compose(self, release, *args, **kwargs):
        env = dict(os.environ)
        options = []
        if self.binding:
            for path in self.binding['env_files']:
                options.extend(('--env-file', str(self.path(path))))
            variables = self.variables()
            for name in variables.values():
                env.pop(name, None)
            if release is None:
                options.extend(('--env-file', str(self.path(self.binding['active_env']))))
            else:
                env.update({name: release['images'][service]['tag'] for service, name in variables.items()})
        else:
            env['CICD_IMAGE'] = release['tag']
        manifest = self.manifest()
        files = [part for path in self.manifests() for part in ('--file', str(path))]
        return self.command('docker', 'compose', '--project-name', self.project,
                            '--project-directory', str(manifest.parent), *files, *options, *args, env=env, **kwargs)

    def verify_deployment(self, release, compose_release):
        images = self.images(release)
        for service in self.services():
            ids = self.compose(compose_release, 'ps', '-q', service, capture=True).splitlines()
            if not ids:
                raise Failure(f'No running container for {service}')
            for container in ids:
                details = self.command('docker', 'inspect', '--format', '{{.Image}} {{.State.Running}}',
                                       container, capture=True)
                if details != images[service]['image_id'] + ' true':
                    raise Failure(f'Unexpected runtime image or state for {service}')
        spec = self.settings['deploy']
        for check in spec.get('probes', []):
            self.message(f'HTTP {check.get("status", 200)} {check["url"]}')
            probe(check, spec.get('timeout', 45))

    def managed_active_env(self):
        path = self.path(self.binding['active_env'])
        keys = set(self.variables().values())
        for line in path.read_text().splitlines():
            if line and not line.lstrip().startswith('#') and line.partition('=')[0] not in keys:
                raise Failure('The existing active.env contains settings besides managed image references')
        return path

    def adopt(self, state, commit):
        if not self.binding or state['active']:
            raise Failure('Adoption requires an existing deployment and an empty release state')
        self.managed_active_env()
        rendered = json.loads(self.compose(None, 'config', '--format', 'json', capture=True))
        images = {}
        for service in self.services():
            tag = rendered['services'][service]['image']
            if not tag.endswith(':' + commit):
                raise Failure(f'The existing {service} image is not tagged with the selected Git revision')
            images[service] = {'tag': tag, 'image_id': self.image_id(tag)}
        release = {'commit': commit, 'images': images, 'adopted_at': now(),
                   'manifest_sha256': self.manifest_digest()}
        self.verify_deployment(release, None)
        state.update(active=release, initialized=True)
        self.save(state)
        self.message(f'Adopted the running {self.project} release at {commit}')

    def apply(self, release):
        spec = self.settings['deploy']
        if self.manifest_digest() != release['manifest_sha256']:
            raise Failure('Compose manifest changed since this release was recorded')
        images = self.images(release)
        if set(images) != set(self.services()) or any(self.image_id(image['tag']) != image['image_id']
                                                     for image in images.values()):
            raise Failure('A managed image no longer matches its recorded release')
        active_env = self.managed_active_env() if self.binding else None
        rendered = json.loads(self.compose(release, 'config', '--format', 'json', capture=True))
        if any(rendered['services'].get(service, {}).get('image') != image['tag'] for service, image in images.items()):
            raise Failure('Compose did not resolve the expected image for every managed service')
        timeout = spec.get('timeout', 45)
        self.compose(release, 'up', '--detach', '--no-deps', '--no-build', '--pull', 'never',
                     '--wait', '--wait-timeout', str(timeout), *self.services(), timeout=timeout + 25)
        self.verify_deployment(release, release)
        if active_env:
            save_text(active_env, ''.join(f'{name}={images[service]["tag"]}\n' for service, name in self.variables().items()))

    def recover(self, state):
        pending = state['pending']
        if not pending:
            return
        target = pending['target']
        self.message('Recovering the previously verified deployment')
        if state['active']:
            self.apply(state['active'])
        else:
            self.compose(target, 'stop', *self.services())
        state['pending'] = None
        self.save(state)

    def activate(self, state, release):
        if not state['active']:
            if self.binding:
                raise Failure('Adopt the currently deployed release before changing a bound project')
            existing = self.command('docker', 'ps', '-aq', '--filter',
                                    f'label=com.docker.compose.project={self.project}', capture=True)
            managed = state.get('initialized') is True
            if existing and not managed:
                raise Failure(f'Compose project {self.project} already exists outside this deployment state')
        state['initialized'] = True
        state['pending'] = {'target': release, 'started_at': now()}
        self.save(state)
        try:
            self.apply(release)
        except (Failure, OSError, ValueError, KeyError) as error:
            try:
                self.recover(state)
            except (Failure, OSError, ValueError, KeyError) as recovery:
                raise Failure(f'Deploy failed ({error}); recovery remains pending ({recovery})') from recovery
            raise Failure(f'Deploy failed ({error}); previous deployment state restored') from error
        state.update(active=release, previous=state['active'], pending=None)
        self.save(state)

    def run(self, mode, ref=None, schema_ready=False):
        with self.lock():
            state = self.state()
            if state['pending']:
                with self.deployment_lock():
                    self.recover(state)
            if mode == 'recover':
                return
            if mode == 'rollback':
                if not state['previous']:
                    raise Failure('No previous verified release')
                with self.deployment_lock():
                    self.activate(state, state['previous'])
                self.message(f'Rolled back to {state["active"]["commit"]}')
                return
            if mode == 'watch':
                remote = self.settings.get('fetch_remote')
                if remote:
                    self.git('fetch', '--no-tags', '--', remote, timeout=180)
            commit = self.revision(ref)
            if mode == 'adopt':
                with self.deployment_lock():
                    self.adopt(state, commit)
                return
            deploy = mode == 'run' or (mode == 'watch' and self.settings.get('auto_deploy', False))
            build = deploy or mode == 'prepare'
            if build and not ('build' in self.settings and 'deploy' in self.settings):
                raise Failure('This project has no deployment configuration')
            if mode == 'watch':
                last = (state['active'] or {}).get('commit') if deploy else state.get('checked')
                if last == commit:
                    self.message(f'{self.name} is already verified at {commit}')
                    return
                if self.settings.get('artifact', {}).get('required') and not self.artifact_path(commit).is_file():
                    self.message(f'Waiting for a locally verified artifact for {commit}')
                    return
            migration_paths = self.binding.get('migration_paths', [])
            if deploy and not schema_ready and migration_paths and state['active'] and self.git(
                    'diff', '--name-only', state['active']['commit'], commit, '--', *migration_paths, capture=True):
                raise Failure('Database migration paths changed; the release requires a separate schema migration')
            run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + secrets.token_hex(4)
            log_path = self.root / f'{run_id}.log'
            result = {'id': run_id, 'commit': commit, 'mode': mode, 'status': 'running', 'started_at': now()}
            result_path = self.root / f'{run_id}.json'
            save_json(result_path, result)
            with log_path.open('x', encoding='utf-8') as self.log:
                try:
                    self.message(f'{self.name} {commit}; log {log_path}')
                    with self.snapshot(commit) as checkout:
                        if self.settings.get('artifact', {}).get('required'):
                            self.import_artifact(checkout, commit)
                        self.checks(checkout)
                        state['checked'] = commit
                        self.save(state)
                        if mode == 'pack':
                            self.export_artifact(checkout, commit)
                        if build:
                            release = self.build(commit, run_id, checkout)
                            result['release'] = release
                            if deploy:
                                with self.deployment_lock():
                                    self.activate(state, release)
                    result['status'] = 'passed'
                    self.message('Pipeline passed')
                except BaseException as error:
                    result.update(status='failed', error=str(error))
                    raise
                finally:
                    result['finished_at'] = now()
                    save_json(result_path, result)
                    self.log = None

    def report(self, action):
        if action == 'status':
            print(json.dumps(self.state(), indent=2))
        else:
            for path in sorted(self.root.glob('20*.json'), reverse=True):
                item = read_json(path)
                print(item['id'], item['mode'], item['status'], item['commit'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=os.environ.get('CICD_CONFIG', '~/.config/cicd-modular/projects.json'))
    parser.add_argument('--home', type=Path, default=os.environ.get('CICD_HOME', '~/.local/share/cicd-modular'))
    parser.add_argument('action', choices=('check', 'pack', 'prepare', 'run', 'watch', 'status', 'history', 'adopt', 'rollback', 'recover'))
    parser.add_argument('project')
    parser.add_argument('--ref', help='Override the configured Git reference for a manual check or run')
    parser.add_argument('--schema-ready', action='store_true',
                        help='Acknowledge that a separate database migration has already been run')
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        if args.ref and args.action not in ('check', 'pack', 'prepare', 'run', 'adopt'):
            raise Failure('--ref applies only to check, pack, prepare, run and adopt')
        if args.schema_ready and args.action != 'run':
            raise Failure('--schema-ready applies only to a manual run')
        config = args.config.expanduser().resolve()
        pipeline = Pipeline(args.project, read_json(config)['projects'][args.project],
                            config.parent, args.home.expanduser().resolve())
        if args.action in ('status', 'history'):
            pipeline.report(args.action)
        else:
            pipeline.run(args.action, args.ref, args.schema_ready)
    except (Failure, OSError, ValueError, KeyError) as error:
        print(f'Pipeline error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
