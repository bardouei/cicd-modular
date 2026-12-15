# CI/CD Modular dashboard

This optional console uses the existing Linux runner. The browser connects to a single-operator FastAPI service over HTTPS. A separate systemd service reads the runner state and accepts a small set of operations on a local Unix socket. A panel administrator can change production releases. Restrict access to trusted operators, preferably on a private network.

## New servers

Use [the standalone setup guide](SETUP.fa.md) for a fresh instance. From the repository root run `sudo ./dashboard/install.sh ci.example.org` with your DNS name. The default listener is 127.0.0.1:18292. Use `--port PORT` for another loopback port or `--edge-network NAME` for an existing Docker proxy network. Merge `/opt/cicd-dashboard/Caddyfile.example` into your HTTPS proxy configuration. Transfer `/root/cicd-first-login/CI-Activation.html` privately to the administrator and remove both copies after enrollment. Use `sudo ./dashboard/install.sh --upgrade` for subsequent managed upgrades.

Project display settings are optional fields in each project's `dashboard` object in projects.json. Set `title`, `repository`, `icon` and `color` to customize presentation. For manual release control set `allow_release` to a boolean. Without this flag the previous auto_deploy policy applies. The panel displays the configured ref, uses browser local time and reads check-only projects without requiring a Compose definition. Existing manual installations should copy any custom display labels into these fields before updating. Manual builds now require the UI source and lockfile as the Dockerfile builds the frontend.

## Local build and tests

Use Python 3.12 and Node 22 or newer. From the dashboard directory run

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt httpx
(cd ui && npm ci && npm run build)
.venv/bin/python -m unittest discover -s tests -v
```

The tests use isolated state and simulated commands. The dashboard reads the most recent 60 run files per project, shows up to 400 lines from the last 64 KiB per log and polls the log through an authenticated event stream. Output filtering is best effort. Keep secrets out of build output. CPU and RAM samples are collected every three seconds and held in memory for three minutes. The success percentage uses completed runs in the last 24 hours within the displayed history.

## Manual Linux deployment

Install the runner first. Use a dedicated system account named `cicd-panel` with its own group and no login shell. Run as administrator on the deployment host with the built dashboard directory as the working directory. The adapter requires the host's existing runner configuration and must remain owned by root. The web container does not need the Docker socket, GitHub keys or project configuration.

```sh
id cicd-panel || useradd --system --no-create-home --shell /usr/sbin/nologin --user-group cicd-panel
install -d -m 700 -o cicd-panel -g cicd-panel /var/lib/cicd-dashboard
install -D -m 644 broker.py /opt/cicd-modular/dashboard/broker.py
install -m 644 cicd-dashboard-broker.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now cicd-dashboard-broker
```

Create a private `.env` next to the Compose file. Set `PANEL_UID` and `PANEL_GID` to the numeric UID and GID of that account. Set `EDGE_NETWORK` to the existing reverse proxy network and `PANEL_ORIGIN` to the exact HTTPS origin without a trailing slash. Keep this directory private. Run `docker compose up -d --build --wait`. The reverse proxy should terminate TLS, limit request bodies to 8 KiB, forward to `modular-dashboard:8080` and disable buffering for the live stream.

### First login

On the operator's private workstation, run `.venv/bin/python provision.py https://ci.example.org /path/to/new-private-folder` with your real origin. The files contain sensitive enrollment material.

* Transfer only `activation.json` over an authenticated channel and install it in `/var/lib/cicd-dashboard/` with mode 0600 and ownership `cicd-panel:cicd-panel`. Remove the workstation copy of that JSON after verifying the transfer.
* Open the local `CI-Activation.html` on the workstation, scan the QR code with an authenticator and set a password of at least 12 characters. Enter the six-digit code and delete the HTML after success.
* The account is named admin. Later logins only ask for password and a fresh code. The authenticated cookie expires after eight hours. The invitation cannot create another account. Protect the persistent state directory and backups because SQLite stores the TOTP seed, hashed password, session digests and audit records.

### Operations

Manual deployment targets the configured branch tip in the server mirror. Refresh it through the existing synchronizer before releasing. The runner checks the expected active and target revisions again under its pipeline lock. Its migration gate remains in effect. Rollback restores the recorded image, subject to manifest compatibility. It does not restore database contents or disable automatic deployments. A subsequent synchronization can redeploy main.

The audit list records accepted and rejected requests. Check the runner history for completed builds and the latest manual request status for rollbacks. Process-local status and metrics reset when the broker restarts. To update the broker, wait for running work to finish before restarting its service. To update the UI, rebuild it and redeploy the web container without replacing its persistent directory.

Telegram delivery is off by default. To opt in, set both `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` privately in the deployment environment and recreate the container. The optional notifier sends the repository name, mode, short revision and result of newly completed runs.

### Optional GitHub worker integration

On hosts already using the trusted, administrator-installed GitHub worker in `/usr/local/libexec/cicd-modular/github`, the broker can use that worker's existing release policy for projects configured with its `release-driver.py`. Set `CICD_GITHUB_WORKER=1` in the broker systemd environment only on hosts with this integration, using the same Python runtime and PATH as the worker. The broker serializes with the worker, checks the configured remote tip and current revision, and honors rollout restrictions. The supported worker API provides deployment only. These projects do not expose manual rollback. Other installations require no worker and keep the normal Compose path.
