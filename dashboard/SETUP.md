# Set up the dashboard on a new Linux host

Each installation has its own administrator, two-factor credentials, projects, and run history. Set up Git access and project configuration on the deployment host. The built-in timer can watch a Git remote without hosted CI or a GitHub App.

## 1. Install the runner and dashboard

Use a Linux host with systemd, Python 3.10 or newer, Git, `flock`, Docker Engine, Compose v2 with `--wait`, and Buildx. The installer builds the dashboard in Docker and needs access to the Docker, npm, and PyPI registries. Keep the server clock synchronized for two-factor login.

Point a DNS name such as `ci.example.org` at the host. From the repository root, choose the command for your reverse proxy.

For a reverse proxy running on the host, use the loopback listener.

```sh
sudo ./dashboard/install.sh ci.example.org --port 18292
```

For a containerized reverse proxy, pass the name of its existing Docker network.

```sh
sudo ./dashboard/install.sh ci.example.org --edge-network proxy-network
```

The installer starts the dashboard with an empty project list. Read `/opt/cicd-dashboard/Caddyfile.example`, merge it into your HTTPS configuration, validate the configuration, and reload the proxy. With another proxy, use `127.0.0.1:18292` or `modular-dashboard:8080` as the upstream for the selected mode. Disable buffering for the live log stream, limit request bodies to 8 KiB, and restrict network access to trusted operators.

```sh
curl --fail https://ci.example.org/health
curl -sS -o /dev/null -w '%{http_code}\n' https://ci.example.org/api/summary
```

The first request should succeed. The second should return HTTP 401 before sign-in.

## 2. Enroll the administrator

Transfer `/root/cicd-first-login/CI-Activation.html` to your workstation over an authenticated SSH connection. For an SSH account allowed to read the file with non-interactive sudo, this example saves a private local copy.

```sh
umask 077
mkdir -m 700 ~/ci-example-access
ssh admin@SERVER 'sudo -n cat /root/cicd-first-login/CI-Activation.html' > ~/ci-example-access/CI-Activation.html
```

Open the HTML locally in your browser. The enrollment button is labeled «فعال‌سازی حساب مدیر». Scan the QR code with your authenticator, choose a password of at least 12 characters, and enter the six-digit code. After enrolling, delete the invitation on the workstation and server. The sign-in username is `admin`.

## 3. Register and check a project

Prepare a Git credential on the server with read access to the repository. Keep keys and tokens out of repository URLs and configuration committed to Git. Deployable projects need a root-level Dockerfile and an application that listens on the configured container port. Only register repositories controlled by trusted maintainers. The runner can execute their code and manage the host's Docker daemon.

This Node example reads `main`, expects a lockfile and an `npm test` script, and uses `/health` for the deployment probe. Set the repository URL and change the ports if needed.

```sh
sudo install -d -m 0700 /var/lib/cicd-modular/repos
sudo git clone --mirror git@example.org:team/store.git /var/lib/cicd-modular/repos/store.git
sudo cicd-project store --profile node --title 'Store' \
  --repo /var/lib/cicd-modular/repos/store.git --branch main \
  --fetch-remote origin --publish 18080:3000 --health-path /health
sudo cicd-modular check store
sudo cicd-modular run store
curl --fail http://127.0.0.1:18080/health
sudo systemctl enable --now cicd-modular@store.timer
```

The dashboard reads the registered project from the server. The timer fetches and checks changes. For unattended deployment, add `--auto-deploy` when registering a new project with `--publish`. For an existing project, set `auto_deploy` for that project in `/etc/cicd-modular/projects.json`. Run `sudo cicd-modular watch store` to process the configured branch immediately.

| Option | Behavior |
| --- | --- |
| `--profile static` | Check that `index.html` exists and is nonempty. |
| `--profile node` | Run `npm ci` and `npm test` in Node 22. |
| `--profile python` | Discover and run unittest tests under `tests` in Python 3.12. |
| `--publish 18080:3000` | Configure a Compose service on the server's loopback port 18080. Omit this option for a check-only project. |
| `--auto-deploy` | Allow the timer to deploy verified revisions. Requires `--publish`. |
| `--fetch-remote origin` | Refresh an authorized mirror when `watch` runs. Omit it for a mirror synchronized by another service. |

For example, register a check-only project that is already present on the server.

```sh
sudo cicd-project reports --repo /srv/git/reports.git --profile python --title 'Reports'
sudo cicd-modular check reports
```

## 4. Customize, upgrade, and recover

Use `/etc/cicd-modular/projects.json` for custom verification commands, environment settings, or multi-service Compose applications. Give each project a unique name and port. Registration refuses to overwrite an existing project. See the [runner configuration and commands](../README.md).

Optional display and control settings belong next to `verify` in the project's configuration.

```json
{
  "dashboard": {
    "title": "Store",
    "repository": "team/store",
    "icon": "web",
    "color": "teal",
    "allow_release": true
  }
}
```

Available icons are `web`, `desktop`, `bot`, `admin`, `office`, `school`, `api`, `database`, and `code`. Available colors are `blue`, `violet`, `teal`, `pink`, `orange`, and `indigo`. The panel uses `auto_deploy` as the default when `allow_release` is absent. Set `allow_release` to `false` to disable panel release and rollback controls.

Back up the configuration and state privately before an upgrade. For a dashboard created by this installer, run the following command from the updated source tree.

```sh
sudo ./dashboard/install.sh --upgrade
```

The upgrade preserves account and project data. For manually installed instances, follow the [dashboard operations reference](README.md). Dashboard rollback restores a previously verified image. Database recovery follows the application's database backup and restore procedure.
