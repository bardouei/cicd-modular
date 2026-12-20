# CI/CD Modular

[![Pipeline and dashboard tests](https://github.com/bardouei/cicd-modular/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/bardouei/cicd-modular/actions/workflows/ci.yml)

[Contributing](CONTRIBUTING.md) · [Change log](CHANGELOG.md)

A small self-hosted CI/CD runner for trusted Git projects. Run checks, package tested artifacts, build an image with Docker Buildx, and deploy with Docker Compose. Release state, images, logs, and scheduling stay on your Linux host. Local verification runs on Linux or macOS.

## Optional dashboard

The dashboard provides a Persian operator interface with two-factor sign-in, project history, live logs, resource charts, and confirmed release controls. Each installation has its own project state and account.

Use the [English setup and usage guide](dashboard/SETUP.md) for a new Linux host. See the [dashboard operations reference](dashboard/README.md) for manual installations, upgrades, and configuration.

## Requirements

- Python 3.10 or newer and Git.
- Docker Engine with Compose and Buildx for Linux deployments.
- A Git checkout or a bare mirror that contains the trusted branch.
- An administrator-controlled Compose manifest and pipeline configuration. The Linux installer uses the host Docker daemon with administrator privileges. Keep untrusted pull requests on a separate runner.

## Quick start

Clone the module and run its tests from the repository root.

```sh
git clone https://github.com/bardouei/cicd-modular.git
cd cicd-modular
python3 -B -m unittest discover -s tests -v
```

Install the runner on the Linux deployment host from the same source tree.

```sh
sudo ./install.sh
```

Create the sample site on the same host. It will listen on the server's loopback interface.

```sh
sample_dir=$(mktemp -d)
printf '<!doctype html><title>CI/CD example</title><h1>CI/CD example</h1>\n' > "$sample_dir/index.html"
cp examples/static-site/Dockerfile.example "$sample_dir/Dockerfile"
git -C "$sample_dir" init -b main
git -C "$sample_dir" add Dockerfile index.html
git -C "$sample_dir" -c user.name='CI Example' -c user.email='ci@example.org' \
  commit -m 'Add the example site'
sudo install -d -m 0700 /var/lib/cicd-modular/repos
sudo git clone --bare "$sample_dir" /var/lib/cicd-modular/repos/example-site.git
sudo cicd-project example-site --profile static \
  --repo /var/lib/cicd-modular/repos/example-site.git --publish 18281:8080
```

Verify, deploy, and check the active site.

```sh
sudo cicd-modular check example-site
sudo cicd-modular run example-site
sudo cicd-modular status example-site
curl --fail http://127.0.0.1:18281/
```

Use the [dashboard setup guide](dashboard/SETUP.md#3-register-and-check-a-project) to register a real remote repository or enable unattended deployment. The [static-site example](examples/static-site/) also includes a complete project profile and Compose manifest.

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

Docker verification can use `verify.postgres` to start an isolated PostgreSQL test fixture. Verification containers share its private loopback interface. Each run creates fresh test databases and removes the fixture and its network afterwards.

Deployment checks the actual running image and probes the service. If a release fails, it restores the last verified image. On the first failure it stops the services started by the new deployment. Keep the previous image and the recorded Compose manifest available for recovery. Configure `binding.migration_paths` to hold automatic releases when schema files change. After a reviewed migration has finished, release that revision manually with `run --schema-ready`. Rollback restores images and does not reverse database schema changes.

## Scheduling and upgrades

The included systemd timer polls the configured branch about every three minutes after the previous run finishes. Set `fetch_remote` to refresh an authorized server-side mirror first. With a push mirror, the timer reads its local branch. Set `auto_deploy` to build and deploy each newly verified branch tip. A check-only watch records the verification result. When a matching build artifact is required, the timer waits for it. Keep remote credentials and project-specific settings on the host.

```sh
sudo systemctl enable --now cicd-modular@example-site.timer
systemctl list-timers 'cicd-modular@*'
sudo journalctl -u cicd-modular@example-site.service -n 40
```

Copy a newer version to the host and run `./install.sh` again. The installer keeps the project configuration and state. Keep one host-wide pipeline lock and separate Compose names and ports for distinct environments.

## License

MIT.
