import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import broker
import pyotp
import webapp
from fastapi.testclient import TestClient


class Web(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        self.secret = pyotp.random_base32()
        self.invite = "activation-token"
        self.file = data / "activation.json"
        self.file.write_text(
            json.dumps({"hash": webapp.digest(self.invite), "otp": self.secret})
        )
        patcher = patch.object(webapp, "DATA", data)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(webapp.app, base_url=webapp.ORIGIN)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.headers.update({"origin": webapp.ORIGIN, "x-panel": "1"})
        self.body = {
            "password": "only-a-test-credential",
            "code": pyotp.TOTP(self.secret).now(),
            "invite": self.invite,
        }

    def post(self, route, body):
        return self.client.post("/api/" + route, json=body)

    def test_no_anonymous_data_or_commands(self):
        self.assertEqual(self.client.get("/api/summary").status_code, 401)
        self.assertEqual(self.client.get("/api/log/test/test").status_code, 401)
        self.assertEqual(
            self.post(
                "action",
                {"project": "test", "op": "run", "target": "a" * 40, "active": None},
            ).status_code,
            401,
        )

    def test_origin_and_invitation(self):
        self.assertEqual(self.post("enroll", {"invite": "wrong"}).status_code, 403)
        self.client.headers["origin"] = "https://invalid.example"
        self.assertEqual(self.post("enroll", self.body).status_code, 403)

    def test_activate_only_once_reject_reused_code_and_expire(self):
        self.assertIn(self.secret, self.post("enroll", self.body).json()["uri"])
        self.assertEqual(self.post("login", self.body).status_code, 200)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.post("enroll", self.body).status_code, 409)
        self.assertEqual(self.post("login", self.body).status_code, 401)
        with patch.object(webapp, "rpc", return_value={"projects": []}) as adapter:
            self.assertEqual(
                self.client.get("/api/summary").json()["audit"][0]["action"], "login"
            )
            self.assertEqual(
                self.post(
                    "action",
                    {
                        "project": "test",
                        "op": "rollback",
                        "target": "a" * 40,
                        "active": "b" * 40,
                    },
                ).status_code,
                200,
            )
            self.assertEqual(adapter.call_args.kwargs["op"], "rollback")
            self.assertEqual(
                self.post(
                    "action",
                    {
                        "project": "test",
                        "op": "shell",
                        "target": "a" * 40,
                        "active": "b" * 40,
                    },
                ).status_code,
                422,
            )
        self.post("logout", {})
        self.assertEqual(self.client.get("/api/summary").status_code, 401)

    def test_throttle(self):
        for i in range(8):
            self.assertEqual(
                self.post("login", {**self.body, "invite": "invalid"}).status_code, 403
            )
        self.assertEqual(self.post("login", self.body).status_code, 429)


class Adapter(unittest.TestCase):
    def test_no_command_on_ref_change(self):
        with tempfile.TemporaryDirectory() as d:
            p = broker.GuardedPipeline("sample", {}, Path(d), Path(d))
            p.expected = None
            p.action = "run"
            p.target = "a" * 40
            with (
                patch.object(p, "revision", return_value="b" * 40),
                patch.object(p, "checks") as checks,
            ):
                with self.assertRaises(broker.cicd.Failure):
                    p.run("run", p.target)
                checks.assert_not_called()

    def test_log_redaction(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "log"
            path.write_text(
                "build succeeded\nAuthorization: Bearer not-for-web\npassword=not-for-web"
            )
            text = broker.tail(path)
            self.assertNotIn("not-for-web", text)
            self.assertIn("build succeeded", text)

    def test_allowlist(self):
        with patch.object(
            broker,
            "read",
            return_value={"projects": {"sample": {}}, "repositories": {}},
        ):
            for req in (
                {"op": "log", "project": "sample", "id": "../key"},
                {"op": "shell", "project": "sample"},
                {"op": "run", "project": "../outside"},
            ):
                with self.assertRaises(ValueError):
                    broker.dispatch(req)

    def test_rollback_target_must_match(self):
        with (
            patch.object(
                broker,
                "read",
                return_value={
                    "projects": {
                        "sample": {"build": {}, "deploy": {}, "auto_deploy": True}
                    },
                    "repositories": {},
                },
            ),
            patch.object(
                broker,
                "snapshot",
                return_value={
                    "active": "b" * 40,
                    "previous": "a" * 40,
                    "pending": False,
                    "canRevert": True,
                },
            ),
        ):
            self.assertEqual(
                broker.dispatch(
                    {
                        "op": "rollback",
                        "project": "sample",
                        "target": "c" * 40,
                        "active": "b" * 40,
                    }
                ),
                {"error": "stale"},
            )

    def test_rollback_uses_recorded_target_in_isolated_state(self):
        with tempfile.TemporaryDirectory() as d:
            p = broker.GuardedPipeline("sample", {}, Path(d), Path(d))
            p.expected = "a" * 40
            p.target = "b" * 40
            p.action = "rollback"
            p.save(
                {
                    "active": {"commit": p.expected},
                    "previous": {"commit": p.target},
                    "pending": None,
                }
            )
            with patch.object(p, "apply") as apply:
                p.run("rollback")
                apply.assert_called_once_with({"commit": p.target})
            self.assertEqual(p.state()["active"]["commit"], p.target)
            self.assertEqual(p.state()["previous"]["commit"], p.expected)


class Portability(unittest.TestCase):
    def test_configurable_projects_and_bad_entries(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            config = root / "projects.json"
            config.write_text(
                json.dumps(
                    {
                        "projects": {
                            "docs": {
                                "repo": "private/local/path",
                                "ref": "refs/heads/staging",
                                "dashboard": {
                                    "title": "مستندات",
                                    "repository": "team/docs",
                                    "icon": "web",
                                    "color": "teal",
                                    "secret": "never-copy",
                                },
                            },
                            "broken": {
                                "deploy": {"services": []},
                                "build": {},
                                "repo": "/missing",
                            },
                        }
                    }
                )
            )
            with (
                patch.object(broker, "CONFIG", config),
                patch.object(broker, "ROOT", root),
                patch.object(broker, "NAMES", root / "absent.json"),
            ):
                output = broker.dispatch({"op": "summary"})
            docs, bad = output["projects"]
            self.assertEqual(
                (
                    docs["branch"],
                    docs["repo"],
                    docs["title"],
                    docs["color"],
                    docs["icon"],
                ),
                ("staging", "team/docs", "مستندات", "teal", "web"),
            )
            self.assertTrue(docs["checkOnly"])
            self.assertFalse(docs["canPublish"])
            self.assertTrue(bad["unavailable"])
            self.assertNotIn("never-copy", str(output))
            self.assertNotIn("private/local/path", str(output))

    def test_branch_display_preserves_nested_names(self):
        for ref in (
            "refs/remotes/origin/release/v2",
            "refs/heads/release/v2",
            "release/v2",
        ):
            with self.subTest(ref=ref):
                self.assertEqual(
                    broker.presentation("demo", {"ref": ref}, "demo")["branch"],
                    "release/v2",
                )

    def test_permissions_independent_of_scheduling(self):
        deploy = {"build": {}, "deploy": {}}
        self.assertTrue(broker.can_publish({**deploy, "auto_deploy": True}))
        self.assertFalse(broker.can_publish(deploy))
        self.assertTrue(
            broker.can_publish({**deploy, "dashboard": {"allow_release": True}})
        )
        self.assertFalse(broker.can_publish({"dashboard": {"allow_release": True}}))
        for setting in (False, "yes", 1):
            p = {**deploy, "auto_deploy": True, "dashboard": {"allow_release": setting}}
            with (
                patch.object(broker, "read", return_value={"projects": {"demo": p}}),
                self.assertRaises(ValueError),
            ):
                broker.dispatch({"project": "demo", "op": "run"})

    def test_new_installations_have_distinct_invitations(self):
        import subprocess

        with tempfile.TemporaryDirectory() as name:
            results = []
            for domain in ("one.example.org", "two.example.org"):
                path = Path(name) / domain
                subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        str(Path(broker.__file__).with_name("provision.py")),
                        "https://" + domain,
                        path,
                    ],
                    check=True,
                )
                invitation = json.loads((path / "activation.json").read_text())
                code = pyotp.TOTP(invitation["otp"]).now()
                self.assertEqual(len(code), 6)
                html = (path / "CI-Activation.html").read_text()
                self.assertIn(domain, html)
                self.assertNotIn(invitation["otp"], html)
                results.append(invitation)
            for key in ["hash", "otp"]:
                self.assertNotEqual(results[0][key], results[1][key])


class WorkerIntegration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = {"profile": "demo", "name": "demo-web"}
        self.spec = {
            "ref": "refs/remotes/github/main",
            "auto_deploy": True,
            "release_driver": str(broker.WORKER_DIR / "release-driver.py"),
        }
        self.p = broker.GuardedPipeline("demo", self.spec, self.root, self.root)
        self.p.action = "run"
        self.p.target = "a" * 40
        self.p.expected = None
        self.p.revision = lambda _: self.p.target
        alias = self.root / "names.json"
        alias.write_text(json.dumps({"repositories": {"1": self.repo}}))
        for mocker in (
            patch.object(broker, "NAMES", alias),
            patch.object(broker, "worker"),
        ):
            mocker.start()
            self.addCleanup(mocker.stop)
        broker.worker.REMOTE_REF = self.spec["ref"]
        broker.worker.JOURNAL = self.root
        self.client = broker.worker.Worker.return_value
        self.client.projects = {"demo": self.spec}

    def test_allowlisted_tip_only(self):
        self.client.deploy.return_value = "deployed"
        self.assertEqual(broker.release_with_worker(self.p), "passed")
        self.client.deploy.assert_called_once_with(
            self.repo, self.p.target, self.p.target
        )

    def test_explicit_manual_release_keeps_automatic_deployment_disabled(self):
        self.spec.update(auto_deploy=False, dashboard={"allow_release": True})

        def deploy(repository, commit, tip):
            self.assertEqual((repository, commit, tip), (self.repo, self.p.target, self.p.target))
            self.assertIs(self.client.projects["demo"]["auto_deploy"], True)
            self.assertIs(self.spec["auto_deploy"], False)
            return "deployed"

        self.client.deploy.side_effect = deploy
        self.assertTrue(broker.can_publish(self.spec))
        self.assertEqual(broker.release_with_worker(self.p), "passed")
        self.assertIs(self.spec["auto_deploy"], False)

    def test_held_stale_disabled_and_rollback_are_rejected(self):
        for attr, value in (
            ("action", "rollback"),
            ("expected", "b" * 40),
            ("revision", lambda _: "c" * 40),
        ):
            with (
                patch.object(self.p, attr, value),
                self.assertRaises(broker.cicd.Failure),
            ):
                broker.release_with_worker(self.p)
        for option in (
            {"rollout_only": "b" * 40},
            {"auto_deploy": False},
            {"release_driver": "/tmp/other"},
            {"dashboard": {"allow_release": False}},
        ):
            with patch.dict(self.spec, option), self.assertRaises(broker.cicd.Failure):
                broker.release_with_worker(self.p)
        self.client.deploy.assert_not_called()

    def test_worker_lock_and_permissions(self):
        with (self.root / "worker.lock").open("a") as lock:
            broker.fcntl.flock(lock, broker.fcntl.LOCK_EX)
            self.assertEqual(broker.release_with_worker(self.p), "busy")
        with patch.object(broker, "worker", None):
            self.assertFalse(broker.can_publish(self.spec))
        self.client.deploy.assert_not_called()
