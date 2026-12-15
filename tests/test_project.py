import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cicd
import project


class Registration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.root / "projects.json"
        self.source = self.root / "source"
        self.repo = self.root / "mirror.git"
        self.git("init", "-q", "-b", "release/test", self.source)
        (self.source / "index.html").write_text("First build")
        (self.source / "Dockerfile").write_text("FROM scratch")
        self.commit()
        self.git("clone", "-q", "--mirror", self.source, self.repo)

    def git(self, *args):
        return subprocess.check_output(["git", *args], text=True).strip()

    def commit(self):
        self.git("-C", self.source, "add", ".")
        self.git(
            "-C",
            self.source,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "test",
        )

    def add(self, *extra):
        args = project.parser().parse_args(
            [
                "--config",
                str(self.cfg),
                "--repo",
                str(self.repo),
                "--profile",
                "static",
                "--branch",
                "release/test",
                *extra,
            ]
        )
        project.register(args)

    def test_watch_fetches_changed_mirror_and_checks_without_deploying(self):
        self.add("docs", "--fetch-remote", "origin")
        cfg = json.loads(self.cfg.read_text())["projects"]["docs"]
        self.assertNotIn("deploy", cfg)
        (self.source / "index.html").write_text("Second build")
        self.commit()
        p = cicd.Pipeline("docs", cfg, self.root, self.root / "state")
        p.run("watch")
        self.assertEqual(
            p.state()["checked"], self.git("-C", self.source, "rev-parse", "HEAD")
        )
        self.assertIsNone(p.state()["active"])

    def test_multiple_projects_and_manual_release(self):
        self.add("docs")
        self.add(
            "store",
            "--title",
            "فروشگاه",
            "--publish",
            "18080:8080",
            "--health-path",
            "/health",
        )
        projects = json.loads(self.cfg.read_text())["projects"]
        self.assertEqual(set(projects), {"docs", "store"})
        p = projects["store"]
        self.assertTrue(p["dashboard"]["allow_release"])
        self.assertFalse(p["auto_deploy"])
        self.assertEqual(p["dashboard"]["title"], "فروشگاه")
        self.assertEqual(
            p["deploy"]["probes"][0]["url"], "http://127.0.0.1:18080/health"
        )
        self.assertIn(
            "127.0.0.1:18080:8080", (self.root / "store.compose.yaml").read_text()
        )

    def test_reject_unsafe_inputs_and_collisions_without_overwriting(self):
        self.add("store", "--publish", "18080:8080")
        backup = self.cfg.read_bytes()
        for args in (
            ("store",),
            ("../tmp",),
            ("dashboard",),
            ("api", "--auto-deploy"),
            ("docs", "--fetch-remote", "bad"),
            ("other", "--publish", "18080:80"),
            ("other", "--publish", "0:8000"),
            ("other", "--publish", "12800:80\n"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.add(*args)
        self.assertEqual(self.cfg.read_bytes(), backup)
        self.assertFalse((self.root / "other.compose.yaml").exists())

    def test_cli_missing_branch(self):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                project.__file__,
                "demo",
                "--config",
                self.cfg,
                "--repo",
                self.repo,
                "--profile",
                "python",
            ],
            check=False,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.cfg.exists())
