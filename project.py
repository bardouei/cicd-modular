#!/usr/bin/python3 -I
"""Register a trusted local Git checkout or mirror without editing existing projects."""

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cicd

PROFILES = {
    "static": (
        {
            "executor": "host",
            "steps": [
                [
                    "python3",
                    "-I",
                    "-c",
                    "from pathlib import Path; assert Path('index.html').stat().st_size > 0",
                ]
            ],
        },
        "web",
    ),
    "node": (
        {"image": "node:22-bookworm-slim", "steps": [["npm", "ci"], ["npm", "test"]]},
        "api",
    ),
    "python": (
        {
            "image": "python:3.12-slim",
            "steps": [["python", "-m", "unittest", "discover", "-s", "tests", "-v"]],
        },
        "code",
    ),
}


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name")
    p.add_argument(
        "--config", type=Path, default=Path("/etc/cicd-modular/projects.json")
    )
    p.add_argument(
        "--repo", type=Path, required=True, help="Existing local Git repository"
    )
    p.add_argument("--branch", default="main")
    p.add_argument("--title")
    p.add_argument("--profile", choices=PROFILES, required=True)
    p.add_argument(
        "--fetch-remote",
        help="Remote configured with a fetch refspec into refs/heads/*",
    )
    p.add_argument(
        "--publish", help="Allow panel releases to 127.0.0.1:HOST_PORT:CONTAINER_PORT"
    )
    p.add_argument("--health-path", default="/")
    p.add_argument(
        "--auto-deploy",
        action="store_true",
        help="Deploy during watch (timer enabled separately)",
    )
    return p


def git(repo, *argv):
    return subprocess.check_output(
        ["git", "-C", str(repo), *argv],
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=15,
    ).strip()


def register(args):
    if not cicd.NAME.fullmatch(args.name) or args.name in {"repos", "dashboard"}:
        raise ValueError("Invalid or reserved project name")
    config, repo = (
        args.config.expanduser().resolve(),
        args.repo.expanduser().resolve(strict=True),
    )
    ref = "refs/heads/" + args.branch
    if (
        args.branch.startswith("-")
        or git(repo, "check-ref-format", "--branch", args.branch) != args.branch
    ):
        raise ValueError("Invalid branch")
    git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
    verify, icon = PROFILES[args.profile]
    project = {
        "repo": str(repo),
        "ref": ref,
        "verify": verify,
        "auto_deploy": args.auto_deploy,
        "dashboard": {
            "title": args.title or args.name,
            "icon": icon,
            "allow_release": bool(args.publish),
        },
    }
    if args.fetch_remote:
        if (
            not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]*", args.fetch_remote)
            or args.fetch_remote not in git(repo, "remote").splitlines()
        ):
            raise ValueError("Unknown Git remote")
        specs = git(
            repo, "config", "--get-all", "remote." + args.fetch_remote + ".fetch"
        ).splitlines()
        if not any(
            s.lstrip("+")
            in {"refs/*:refs/*", "refs/heads/*:refs/heads/*", ref + ":" + ref}
            for s in specs
        ):
            raise ValueError(
                "Use a mirror with a fetch refspec updating the local branch"
            )
        project["fetch_remote"] = args.fetch_remote
    if args.auto_deploy and not args.publish:
        raise ValueError("--auto-deploy requires --publish")
    manifest = config.with_name(args.name + ".compose.yaml")
    if args.publish:
        if not re.fullmatch(r"[0-9]{1,5}:[0-9]{1,5}", args.publish):
            raise ValueError("--publish requires HOST_PORT:CONTAINER_PORT")
        host, container = map(int, args.publish.split(":"))
        if not (1 <= container <= 65535 and 1024 <= host <= 65535):
            raise ValueError("Invalid port, use a host port above 1023")
        if not re.fullmatch(r"/[A-Za-z0-9/_.-]*", args.health_path):
            raise ValueError("Invalid health path")
        git(repo, "cat-file", "-e", ref + ":Dockerfile")
        project["build"] = {"dockerfile": "Dockerfile"}
        project["deploy"] = {
            "compose": manifest.name,
            "services": ["web"],
            "probes": [
                {"url": f"http://127.0.0.1:{host}{args.health_path}", "status": 200}
            ],
        }
    # Serialize registrations and only publish a config referencing a finished manifest.
    with config.with_name(".registration.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = cicd.read_json(config) if config.exists() else {"projects": {}}
        if args.name in data["projects"]:
            raise ValueError("Project already registered")
        if args.publish:
            for other in data["projects"].values():
                if any(
                    s["url"].startswith(f"http://127.0.0.1:{host}/")
                    for s in other.get("deploy", {}).get("probes", [])
                ):
                    raise ValueError("Host port already configured")
            with manifest.open("x") as out:
                out.write(
                    "services:\n  web:\n    image: ${CICD_IMAGE:?Set by cicd-modular}\n"
                    f'    restart: unless-stopped\n    ports: ["127.0.0.1:{host}:{container}"]\n'
                )
        data["projects"][args.name] = project
        cicd.save_text(config, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    os.umask(0o077)
    options = parser()
    args = options.parse_args()
    try:
        register(args)
    except subprocess.SubprocessError:
        options.error(
            "Git check failed. Check the repository, branch, remote and Dockerfile for deployable projects."
        )
    except (ValueError, OSError, KeyError) as exc:
        options.error(str(exc))
    print(
        f"Registered {args.name}. No service started. Verify with cicd-modular check {args.name}"
    )
