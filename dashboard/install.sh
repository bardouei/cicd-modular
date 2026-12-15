#!/bin/sh
# Standalone installation on a new host. No changes to DNS or any reverse proxy.
set -eu
umask 077
src=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
target=/opt/cicd-dashboard
state=/var/lib/cicd-dashboard
activation=/root/cicd-first-login
fail() { echo "$*" >&2; exit 1; }
usage='Usage: sudo ./dashboard/install.sh ci.example.org [--port 18292 | --edge-network NETWORK] or sudo ./dashboard/install.sh --upgrade'
[ "$#" -eq 1 ] || [ "$#" -eq 3 ] || fail "$usage"
mode=install
if [ "$1" = --upgrade ]; then
  [ "$#" -eq 1 ] || fail "$usage"
  mode=upgrade
else
  host=$1
  python3 -I -c '
import re, sys
host = sys.argv[1]
if len(host)>253 or "." not in host or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in host.split(".")):
    sys.exit("Provide a lowercase DNS name without scheme, path or port")
' "$host"
  network=cicd-dashboard-edge
  port=18292
  case "${2:-}" in
    --edge-network)
      network=$3
      case "$network" in ''|-*|*[!A-Za-z0-9_.-]*) fail "$usage";; esac
      port=''
      ;;
    --port)
      port=$3
      case "$port" in ''|0*|*[!0-9]*) fail "$usage";; esac
      [ "$port" -ge 1024 ] && [ "$port" -le 65535 ] || fail "$usage"
      ;;
    '') [ "$#" -eq 1 ] || fail "$usage";;
    *) fail "$usage";;
  esac
fi
[ "$(id -u)" = 0 ] && [ "$(uname -s)" = Linux ] || fail 'Run as root on Linux with systemd.'
exec 9>/run/cicd-dashboard-install.lock
flock -n 9 || fail 'Another installation is in progress.'
command -v docker >/dev/null
docker compose version >/dev/null
docker buildx version >/dev/null
docker info >/dev/null
if [ "$mode" = install ]; then
  [ ! -e "$target" ] && [ ! -e "$state" ] && [ ! -e "$activation" ] || fail 'Existing dashboard or invitation detected. No installation performed.'
  if id cicd-panel >/dev/null 2>&1 || getent group cicd-panel >/dev/null; then
    fail 'Account or group cicd-panel already exists.'
  fi
  if [ -z "$port" ]; then
    docker network inspect "$network" >/dev/null
  else
    python3 -I -c 'import socket,sys; socket.socket().bind(("127.0.0.1",int(sys.argv[1])))' "$port"
  fi
else
  [ -f "$target/.managed" ] && [ -s "$target/.env" ] && [ -d "$state" ] || fail 'Use --upgrade only for a managed installation.'
  id cicd-panel >/dev/null
fi
# Build before touching running services. The allowlist in .dockerignore excludes private files.
docker build -t local/cicd-dashboard:1 "$src"
install -d -m 0700 /var/lib/cicd-modular
exec 8>/var/lib/cicd-modular/pipeline.lock
flock -n 8 || fail 'A pipeline is running. Retry after it finishes.'
"$src/../install.sh"
if [ ! -e /etc/cicd-modular/projects.json ]; then
  printf '%s\n' '{"projects":{}}' > /etc/cicd-modular/projects.json
fi
if [ "$mode" = install ]; then
  if [ -n "$port" ]; then
    docker network create "$network" >/dev/null
  fi
  useradd --system --no-create-home --shell /usr/sbin/nologin --user-group cicd-panel
  install -d -m 0700 "$target"
  install -d -m 0700 -o cicd-panel -g cicd-panel "$state"
  printf 'PANEL_UID=%s\nPANEL_GID=%s\nPANEL_ORIGIN=https://%s\nEDGE_NETWORK=%s\n' \
    "$(id -u cicd-panel)" "$(id -g cicd-panel)" "$host" "$network" > "$target/.env"
  if [ -n "$port" ]; then
    printf 'services:\n  panel:\n    ports: ["127.0.0.1:%s:8080"]\n' "$port" > "$target/compose.override.yaml"
    proxy=127.0.0.1:$port
  else
    proxy=modular-dashboard:8080
  fi
  printf '%s {\n  request_body {\n    max_size 8KB\n  }\n  reverse_proxy %s {\n    flush_interval -1\n  }\n}\n' "$host" "$proxy" > "$target/Caddyfile.example"
  python3 -I "$src/provision.py" "https://$host" "$activation"
  install -m 0600 -o cicd-panel -g cicd-panel "$activation/activation.json" "$state/activation.json"
  unlink "$activation/activation.json"
  touch "$target/.managed"
fi
install -D -m 0644 "$src/broker.py" /opt/cicd-modular/dashboard/broker.py
install -m 0644 "$src/cicd-dashboard-broker.service" /etc/systemd/system/
install -m 0600 "$src/compose.yaml" "$target/compose.yaml"
systemctl daemon-reload
systemctl enable cicd-dashboard-broker.service
systemctl restart cicd-dashboard-broker.service
cd "$target"
docker compose up --no-build -d --wait
echo 'Dashboard healthy. Configure HTTPS using /opt/cicd-dashboard/Caddyfile.example.'
if [ -f "$activation/CI-Activation.html" ]; then
  echo 'Copy /root/cicd-first-login/CI-Activation.html privately to your workstation and delete both copies after enrollment.'
fi
