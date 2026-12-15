# CI/CD Modular

A small self-hosted CI/CD runner for trusted Git projects. Run checks, package tested artifacts, build an image with Docker Buildx, and deploy with Docker Compose. Release state, images, logs, and scheduling stay on your Linux host. Local verification runs on Linux or macOS.

## Install an independent dashboard

[راهنمای فارسی نصب و افزودن پروژه](dashboard/SETUP.fa.md) · [Dashboard reference](dashboard/README.md)

For a fresh Linux host, run `sudo ./dashboard/install.sh ci.example.org` from the source tree with your own hostname. The installer includes the runner, builds the UI in Docker and binds the panel to loopback. Configure HTTPS using the generated Caddy example and retrieve the private first-login file over SSH. Each host gets independent credentials and project state. Register trusted repositories with `sudo cicd-project --help`. The CLI-only installation below remains available.

## Requirements

- Python 3.10 or newer and Git.
- Docker Engine with Compose and Buildx for Linux deployments.
- A Git checkout or a bare mirror that contains the trusted branch.
- An administrator-controlled Compose manifest and pipeline configuration. The Linux installer uses the host Docker daemon with administrator privileges. Keep untrusted pull requests on a separate runner.

## Quick start

Run the module's own tests:

```sh
python3 -B -m unittest discover -s tests -v
```

Prepare a small source repository containing an `index.html` and a `Dockerfile` based on `examples/static-site/Dockerfile.example`. Install on your Linux host from this directory:

```sh
sudo ./install.sh
sudo docker buildx create --name cicd-modular --driver docker-container \
  --driver-opt memory=640m,memory-swap=768m,cpu-period=100000,cpu-quota=100000
sudo install -m 0600 examples/static-site/projects.json /etc/cicd-modular/projects.json
sudo install -m 0600 examples/static-site/compose.yaml /etc/cicd-modular/example-site.compose.yaml
sudo install -d -m 0700 /var/lib/cicd-modular/repos
sudo git init --bare /var/lib/cicd-modular/repos/example-site.git
sudo git -C /var/lib/cicd-modular/repos/example-site.git config receive.denyNonFastForwards true
sudo git -C /var/lib/cicd-modular/repos/example-site.git config receive.denyDeletes true
```

Push a source revision from your workstation and run it on Linux. The deployment example listens on the server's loopback interface.

```sh
git push ssh://USER@SERVER/var/lib/cicd-modular/repos/example-site.git HEAD:refs/heads/main
sudo cicd-modular check example-site
sudo cicd-modular run example-site
sudo cicd-modular status example-site
curl --fail http://127.0.0.1:18281/
```

## Daily operations

| Command | Purpose |
| --- | --- |
| `cicd-modular check PROJECT [--ref REVISION]` | Run checks from an isolated Git snapshot. |
| `cicd-modular pack PROJECT [--ref REVISION]` | Run checks and write a commit-bound build artifact. |
| `cicd-modular prepare PROJECT [--ref REVISION]` | Verify and build release images without starting the Compose services. |
| `cicd-modular adopt PROJECT [--ref REVISION]` | Verify and record the running release of a bound Compose project. |
| `cicd-modular run PROJECT [--ref REVISION]` | Check, build and deploy a revision, then probe it. |
| `cicd-modular watch PROJECT` | Check a synchronized branch and optionally deploy when it changes. |
| `cicd-modular status PROJECT` | Inspect active and previous releases and pending recovery. |
| `cicd-modular history PROJECT` | List recorded runs. Each run has its own log. |
| `cicd-modular rollback PROJECT` | Restore the preceding verified image and check it again. |
| `cicd-modular recover PROJECT` | Recover an interrupted deployment using the saved journal. |

On a workstation use `python3 cicd.py --config PATH --home STATE COMMAND PROJECT`. On Linux the installed launcher defaults to `/etc/cicd-modular/projects.json` and `/var/lib/cicd-modular`.

## Configuration

Every project defines a Git `repo`, a `ref`, and a `verify.steps` list of argument arrays. The Docker executor provisions a separate bounded container for each step in the same temporary checkout. The host executor runs trusted commands with the local toolchain. Docker settings select an `image`, `memory`, `memory_swap`, `cpus`, and optional environment variables.

A deployable project also defines `build` and `deploy`. Set a Dockerfile and builder, and point deployment to a host-managed manifest. Use `CICD_IMAGE` for every declared managed service. Set HTTP probes with a URL and expected status. A probe may include request headers or expected response text.

To compile on a workstation before releasing on a smaller server:

1. Configure `artifact.paths` with the generated paths and run `pack`. It writes `PROJECT/artifacts/COMMIT.tar.gz` inside the state directory.
2. Transfer that archive over an authenticated connection into the corresponding server state directory. Upload under a temporary name and rename it after the transfer succeeds.
3. Sync the same commit to the server mirror. Set `artifact.required: true` in the server profile. The deployment checks the commit and configured paths before importing the archive. Optional `artifact.copy_from_source` entries contain `source` and `target` workspace paths for static files already in Git.
4. Use `build.context` for the paths to stage from the verified workspace and `build.recipe` for a host-managed Dockerfile. This lets the server package tested output into an image with a small runtime base.

Existing Compose projects can supply a `deploy.binding` with the existing project name, image variable mapping, environment files, deployment lock, and active image file. Start with `adopt` on the exact deployed commit. Adoption checks live container image IDs and HTTP probes without recreating containers. Bound builds can declare one recipe per managed service in `build.targets`. Additional Compose overlays are applied in their declared order.

Python-free application commands can use `verify.postgres` to start an isolated PostgreSQL test fixture. Verification containers share its private loopback interface. Each run creates fresh test databases and removes the fixture and its network afterwards.

Deployment checks the actual running image and probes the service. If a release fails, it restores the last verified image. On the first failure it stops the services started by the new deployment. Keep the previous image and the recorded Compose manifest available for recovery. Configure `binding.migration_paths` to hold automatic releases when schema files change. After a reviewed migration has finished, release that revision manually with `run --schema-ready`. Rollback restores images and does not reverse database schema changes.

## Scheduling and upgrades

Set `auto_deploy` to enable deployment when the configured branch advances. A project can also set `fetch_remote` to fetch directly from an authorized remote. With a push mirror, the timer reads its local branch. When an artifact is required, the timer waits until the matching archive is present.

```sh
sudo systemctl enable --now cicd-modular@example-site.timer
systemctl list-timers 'cicd-modular@*'
sudo journalctl -u cicd-modular@example-site.service -n 40
```

Copy a newer version to the host and run `./install.sh` again. The installer keeps the project configuration and state. Keep one host-wide pipeline lock and separate Compose names and ports for distinct environments.

## License

MIT.

## Optional web console

The [dashboard](dashboard/README.md) provides a Persian operator interface with two-factor login, resource charts, project history, live logs and confirmation of manual releases and rollbacks. It reuses the installed runner through a local socket. The command-line installation works independently.
