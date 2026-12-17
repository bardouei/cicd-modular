"""Local, allowlisted adapter. The browser process has no Docker or Git key access."""

import collections
import contextlib
import fcntl
import json
import logging
import os
import re
import shutil
import socketserver
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cicd

logger = logging.getLogger(__name__)
ROOT = Path("/var/lib/cicd-modular")
CONFIG = Path("/etc/cicd-modular/projects.json")
NAMES = CONFIG.with_name("github-projects.json")
SOCKET = Path("/run/cicd-dashboard/runner.sock")
RUN = re.compile(r"20\d{6}T\d{6}-[a-f0-9]{8}")
WORKER_DIR = Path("/usr/local/libexec/cicd-modular/github")
worker = None
if os.getenv("CICD_GITHUB_WORKER") == "1":
    sys.path.insert(0, str(WORKER_DIR))
    import worker

jobs = {}
mutex = threading.Lock()
samples = collections.deque(maxlen=60)


def read(path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text())


def metrics():
    last = None
    while True:
        try:
            values = list(
                map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9])
            )
            total, idle = sum(values), sum(values[3:5])
            mem = {
                s.split(":")[0]: int(s.split()[1])
                for s in Path("/proc/meminfo").read_text().splitlines()
            }
            if last and total > last[0]:
                cpu = 1 - (idle - last[1]) / (total - last[0])
                samples.append(
                    [
                        round(time.time()),
                        round(100 * cpu, 1),
                        round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 1),
                    ]
                )
            last = total, idle
        except (OSError, ValueError, KeyError):
            logger.warning("Cannot read system statistics")
        time.sleep(3)


def presentation(project, settings, repo):
    # Only display fields cross the socket. Never forward Git paths or runner settings.
    meta = settings.get("dashboard", {})
    if not isinstance(meta, dict):
        meta = {}

    def field(key, default):
        value = meta.get(key)
        return (
            value.strip()[:100] if isinstance(value, str) and value.strip() else default
        )

    return {
        "project": project,
        "repo": field("repository", repo),
        "title": field("title", project),
        "icon": field("icon", "code"),
        "color": field("color", "blue"),
        "branch": re.sub(
            r"^refs/(?:heads/|remotes/[^/]+/)", "", settings.get("ref", "HEAD")
        ),
    }


def uses_driver(settings):
    policy = settings.get("dashboard", {})
    return (
        worker is not None
        and settings.get("release_driver") == str(WORKER_DIR / "release-driver.py")
        and settings.get("ref") == worker.REMOTE_REF
        and (
            settings.get("auto_deploy") is True
            or (isinstance(policy, dict) and policy.get("allow_release") is True)
        )
    )


def can_publish(settings):
    policy = settings.get("dashboard", {})
    return (
        (
            uses_driver(settings)
            if "release_driver" in settings
            else "build" in settings and "deploy" in settings
        )
        and isinstance(policy, dict)
        and policy.get("allow_release", settings.get("auto_deploy", False)) is True
    )


def snapshot(project, settings, repo):
    fields = presentation(project, {}, repo)
    try:
        if not isinstance(settings, dict) or not isinstance(
            settings.get("ref", "HEAD"), str
        ):
            raise TypeError("Invalid project")
        fields = presentation(project, settings, repo)
        return {**fields, **project_status(project, settings)}
    except (cicd.Failure, OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("Cannot load project %s", project)
        return dict(
            **fields, unavailable=True, history=[], services=[], canPublish=False
        )


def project_status(project, settings):
    runner = cicd.Pipeline(project, settings, CONFIG.parent, ROOT)
    root = ROOT / project
    state = read(root / "state.json", {})
    history = []
    for path in sorted(root.glob("20*.json"), reverse=True)[:60]:
        if RUN.fullmatch(path.stem):
            row = read(path)
            history.append(
                {
                    key: row.get(key)
                    for key in (
                        "id",
                        "commit",
                        "status",
                        "started_at",
                        "finished_at",
                        "mode",
                    )
                }
            )
    previous = state.get("previous") or {}
    active = state.get("active") or {}
    try:
        head = runner.revision(None)
    except cicd.Failure:
        head = None
    deployable = (
        "deploy" in settings
        and "build" in settings
        and "release_driver" not in settings
    )
    external = "release_driver" in settings
    held = external and bool(
        settings.get("rollout_only") and settings["rollout_only"] != head
    )
    can_revert = bool(
        deployable
        and previous
        and previous.get("manifest_sha256") == runner.manifest_digest()
    )
    return {
        "canPublish": can_publish(settings) and not held,
        "checkOnly": not deployable and not external,
        "external": external,
        "held": held,
        "head": head,
        "active": active.get("commit"),
        "deployed": active.get("built_at") or active.get("adopted_at"),
        "previous": previous.get("commit"),
        "canRevert": can_revert,
        "pending": bool(state.get("pending")),
        "auto": settings.get("auto_deploy", False),
        "services": runner.services() if deployable else [],
        "history": history,
        "job": jobs.get(project),
    }


def tail(path):
    with path.open("rb") as stream:
        start = max(0, os.fstat(stream.fileno()).st_size - 65536)
        stream.seek(start)
        if start:
            stream.readline()
        raw = stream.read(65536).decode(errors="replace")
    raw = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", raw)
    result = []
    for line in raw.splitlines()[-400:]:
        if re.search(
            r"(?i)(authorization:|private key|password|secret|token[=: ]|api[_-]?key|cookie:|bearer |gh[pousr]_|github_pat_|://[^/\s]+@|DATABASE_URL)",
            line,
        ):
            line = "[redacted]"
        result.append(line[:1800])
    return "\n".join(result)


class GuardedPipeline(cicd.Pipeline):
    @contextlib.contextmanager
    def lock(self):
        with super().lock():
            state = self.state()
            if (
                state.get("pending")
                or (state.get("active") or {}).get("commit") != self.expected
            ):
                raise cicd.Failure("stale")
            if self.action == "rollback":
                target = (state.get("previous") or {}).get("commit")
            else:
                target = self.revision(None)
            if target != self.target or not cicd.COMMIT.fullmatch(target or ""):
                raise cicd.Failure("stale")
            yield


def release_with_worker(runner):
    # The installed worker owns its deployment checks and takes the pipeline lock itself.
    # Serialize with its drain/reconcile jobs and never run a command from the request.
    if runner.action != "run" or not uses_driver(runner.settings):
        raise cicd.Failure("stale")
    with (worker.JOURNAL / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        config = read(NAMES)
        matches = [
            v for v in config["repositories"].values() if v["profile"] == runner.name
        ]
        current = worker.Worker(config)
        if (
            len(matches) != 1
            or current.projects.get(runner.name) != runner.settings
            or not can_publish(runner.settings)
        ):
            raise cicd.Failure("stale")
        with runner.lock():
            if (
                runner.settings.get("rollout_only")
                and runner.settings["rollout_only"] != runner.target
            ):
                raise cicd.Failure("stale")
        if runner.settings.get("auto_deploy") is not True:
            # Authorize this checked manual request without enabling unattended releases.
            current.projects[runner.name] = {**runner.settings, "auto_deploy": True}
        result = current.deploy(matches[0], runner.target, runner.target)
        return {
            "deployed": "passed",
            "already-active": "passed",
            "retry": "busy",
            "schema-blocked": "migration",
            "superseded": "stale",
        }.get(result, "failed")


def execute(runner):
    try:
        if "release_driver" in runner.settings:
            status = release_with_worker(runner)
        else:
            runner.run(runner.action, runner.target if runner.action == "run" else None)
            status = "passed"
    except Exception as exc:  # noqa: BLE001 - always finish the job without exposing command output
        status = "failed"
        if "already running" in str(exc) or "locked" in str(exc):
            status = "busy"
        if "migration paths" in str(exc):
            status = "migration"
        if str(exc) == "stale":
            status = "stale"
        logger.error("job failed for %s (%s)", runner.name, status)
    with mutex:
        jobs[runner.name] = {**jobs[runner.name], "status": status}


def dispatch(req):
    projects = read(CONFIG)["projects"]
    if req["op"] == "health":
        return {"ok": True}
    names = {
        row["profile"]: row["name"]
        for row in read(NAMES, {}).get("repositories", {}).values()
    }
    if req["op"] == "summary":
        disk = shutil.disk_usage(ROOT)
        return {
            "projects": [snapshot(k, v, names.get(k, k)) for k, v in projects.items()],
            "metrics": list(samples),
            "disk": round(100 * disk.used / disk.total, 1),
        }
    key = req["project"]
    if key not in projects or not cicd.NAME.fullmatch(key):
        raise ValueError()
    if req["op"] == "log" and RUN.fullmatch(req["id"]):
        return {"text": tail(ROOT / key / (req["id"] + ".log"))}
    if req["op"] not in ("run", "rollback") or not can_publish(projects[key]):
        raise ValueError()
    with mutex:
        if any(j["status"] == "running" for j in jobs.values()):
            return {"error": "busy"}
        s = snapshot(key, projects[key], names.get(key, key))
        revert = req["op"] == "rollback"
        if (
            s.get("unavailable")
            or s.get("held")
            or s["pending"]
            or (revert and not s["canRevert"])
            or not req["target"]
            or (
                req["active"] != s["active"]
                or req["target"] != s["previous" if revert else "head"]
            )
        ):
            return {"error": "stale"}
        runner = GuardedPipeline(key, projects[key], CONFIG.parent, ROOT)
        runner.target, runner.expected, runner.action = (
            req["target"],
            req["active"],
            req["op"],
        )
        job = {
            "status": "running",
            "action": req["op"],
            "target": runner.target,
            "time": int(time.time()),
        }
        jobs[key] = job
        threading.Thread(target=execute, args=(runner,), daemon=False).start()
        return job


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(6)
        try:
            result = dispatch(json.loads(self.rfile.readline(2048)))
        except (ValueError, KeyError, TypeError, FileNotFoundError):
            result = {"error": "invalid"}
        except Exception:
            logger.exception("Runner unavailable")
            result = {"error": "offline"}
        self.wfile.write(json.dumps(result).encode() + b"\n")


if __name__ == "__main__":
    os.umask(0o077)
    SOCKET.unlink(missing_ok=True)
    threading.Thread(target=metrics, daemon=True).start()
    with socketserver.ThreadingUnixStreamServer(str(SOCKET), Handler) as service:
        os.chmod(SOCKET, 0o660)
        service.serve_forever()
