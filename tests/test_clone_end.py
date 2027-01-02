"""Simulated BD2 close requests. No viewer process or Windows session is touched."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.utils import clone_desktop as desktop
from src.utils import clone_guard as guard


class EndCloneTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = guard.Endpoint("b" * 32, 1, 15, 9001)
        self.request = self.dir / f"request-{self.target.token}.txt"
        self.enterContext(mock.patch.object(desktop, "DATA_DIR", self.dir))
        self.enterContext(mock.patch.object(guard, "_bound", self.target))
        self.inside = self.enterContext(mock.patch.object(desktop, "in_clone", return_value=False))
        self.endpoint = self.enterContext(
            mock.patch.object(guard, "endpoint", return_value=self.target)
        )
        self.enterContext(mock.patch.object(guard, "_present", return_value=False))
        self.enterContext(mock.patch.object(guard, "child_id", side_effect=self.child))
        self.now = 0.0
        self.calls = []
        self.clear_at = 20.9
        self.answer = "ok"
        self.enterContext(mock.patch.object(guard, "time", self))

    def time(self):
        return 1000 + self.now

    def monotonic(self):
        return self.now

    def child(self):
        return 15 if self.now < self.clear_at else None

    def sleep(self, seconds):
        self.now += seconds
        if self.request.exists():
            how, nonce, expiry = self.request.read_text(encoding="ascii").split()
            self.assertGreater(int(expiry), 116444736000000000)
            self.calls.append(how)
            self.request.unlink()
            if self.answer:
                (self.dir / f"ack-{nonce}.txt").write_text(self.answer, encoding="ascii")

    def test_requires_ack_and_waits_for_actual_sign_out(self):
        self.assertTrue(desktop.end_clone())
        self.assertGreaterEqual(self.now, self.clear_at)
        self.assertLess(self.now, self.clear_at + 1)
        self.assertEqual(["end"], self.calls)

    def test_timeout_does_not_issue_another_command(self):
        self.assertFalse(desktop.end_clone(timeout=3))
        self.assertEqual(["end"], self.calls)

    def test_missing_viewer_or_replaced_endpoint_cannot_be_targeted(self):
        self.assertFalse(desktop.end_clone(expected=guard.Endpoint("a" * 32, 1, 15, 9001)))
        self.endpoint.return_value = None
        self.assertFalse(desktop.end_clone())
        self.assertFalse(self.request.exists())

    def test_deleting_a_request_does_not_authorize_fallback(self):
        self.inside.return_value = True
        for result in (None, "refused"):
            self.answer = result
            self.assertFalse(desktop.end_from_inside(wait=1))
        self.assertEqual(["end", "end"], self.calls)

    def test_inside_uses_bound_viewer_only(self):
        self.inside.return_value = True
        self.assertTrue(desktop.end_from_inside("move"))
        self.endpoint.return_value = guard.Endpoint("a" * 32, 1, 15, 9001)
        self.assertFalse(desktop.end_from_inside())
        self.assertEqual(["move"], self.calls)

    def test_request_collision_never_overwrites_pending_action(self):
        self.request.write_text("other", encoding="ascii")
        self.assertFalse(desktop.end_clone())
        self.assertEqual("other", self.request.read_text(encoding="ascii"))
