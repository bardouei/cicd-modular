import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pyotp
from fastapi.testclient import TestClient

import broker
import webapp


class Web(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        self.secret = pyotp.random_base32()
        self.invite = "activation-token"
        self.file = data / "activation.json"
        self.file.write_text(
            json.dumps(dict(hash=webapp.digest(self.invite), otp=self.secret))
        )
        patcher = patch.object(webapp, "DATA", data)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(webapp.app, base_url=webapp.ORIGIN)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.headers.update({"origin": webapp.ORIGIN, "x-panel": "1"})
        self.body = dict(
            password="only-a-test-credential",
            code=pyotp.TOTP(self.secret).now(),
            invite=self.invite,
        )

    def post(self, route, body):
        return self.client.post("/api/" + route, json=body)

    def test_no_anonymous_data_or_commands(self):
        self.assertEqual(self.client.get("/api/summary").status_code, 401)
        self.assertEqual(self.client.get("/api/log/test/test").status_code, 401)
        self.assertEqual(
            self.post(
                "action", dict(project="test", op="run", target="a" * 40, active=None)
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
                    dict(
                        project="test", op="rollback", target="a" * 40, active="b" * 40
                    ),
                ).status_code,
                200,
            )
            self.assertEqual(adapter.call_args.kwargs["op"], "rollback")
            self.assertEqual(
                self.post(
                    "action",
                    dict(project="test", op="shell", target="a" * 40, active="b" * 40),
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
                    "projects": {"sample": {"auto_deploy": True}},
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
                    dict(
                        op="rollback",
                        project="sample",
                        target="c" * 40,
                        active="b" * 40,
                    )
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
                dict(
                    active={"commit": p.expected},
                    previous={"commit": p.target},
                    pending=None,
                )
            )
            with patch.object(p, "apply") as apply:
                p.run("rollback")
                apply.assert_called_once_with({"commit": p.target})
            self.assertEqual(p.state()["active"]["commit"], p.target)
            self.assertEqual(p.state()["previous"]["commit"], p.expected)
