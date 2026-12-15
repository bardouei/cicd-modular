#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
  echo 'Run the Linux installer as root.' >&2
  exit 1
fi
source_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
for command in python3 git docker systemctl; do
  command -v "$command" >/dev/null
done
python3 -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10 or newer is required"'
docker compose version >/dev/null
docker buildx version >/dev/null
if [ -e /usr/local/bin/cicd-modular ] || [ -L /usr/local/bin/cicd-modular ]; then
  [ "$(readlink /usr/local/bin/cicd-modular || true)" = /opt/cicd-modular/launcher ] || {
    echo 'The cicd-modular executable already exists and is not managed by this installer.' >&2
    exit 1
  }
fi

if [ -e /usr/local/bin/cicd-project ] || [ -L /usr/local/bin/cicd-project ]; then
  [ "$(readlink /usr/local/bin/cicd-project || true)" = /opt/cicd-modular/project.py ] || {
    echo 'Unmanaged cicd-project executable already exists.' >&2
    exit 1
  }
fi
install -d -m 0755 /opt/cicd-modular /opt/cicd-modular/tests /opt/cicd-modular/examples
install -d -m 0700 /etc/cicd-modular /var/lib/cicd-modular
stage=$(mktemp -d /opt/cicd-modular/.install.XXXXXX)
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 1' HUP INT TERM
install -m 0755 "$source_dir/cicd.py" "$stage/cicd.py"
install -m 0755 "$source_dir/project.py" "$stage/project.py"
mv -f "$stage/project.py" /opt/cicd-modular/project.py
install -m 0755 "$source_dir/launcher" "$stage/launcher"
mv -f "$stage/cicd.py" /opt/cicd-modular/cicd.py
mv -f "$stage/launcher" /opt/cicd-modular/launcher
install -m 0644 "$source_dir/README.md" /opt/cicd-modular/README.md
install -m 0644 "$source_dir/tests/test_cicd.py" /opt/cicd-modular/tests/test_cicd.py
# Local server profiles may contain private settings. Ship only the public example.
install -d -m 0755 /opt/cicd-modular/examples/static-site
for sample in compose.yaml Dockerfile.example projects.json; do
  install -m 0644 "$source_dir/examples/static-site/$sample" /opt/cicd-modular/examples/static-site/
done
if [ ! -L /usr/local/bin/cicd-project ]; then
  ln -s /opt/cicd-modular/project.py /usr/local/bin/cicd-project
fi
install -m 0644 "$source_dir/systemd/cicd-modular@.service" /etc/systemd/system/cicd-modular@.service
install -m 0644 "$source_dir/systemd/cicd-modular@.timer" /etc/systemd/system/cicd-modular@.timer
if [ ! -L /usr/local/bin/cicd-modular ]; then
  ln -s /opt/cicd-modular/launcher /usr/local/bin/cicd-modular
fi
systemctl daemon-reload
echo 'Installed cicd-modular. Timers are enabled per project.'
