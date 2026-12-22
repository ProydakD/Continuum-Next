import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_next import Store
from continuum_next.cli import render


class WorkspaceStatus(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Path(work.name) / "work.sqlite3"
        self.store = Store(self.db, actor="reader", lazy=True)

    def test_empty_lazy_store_does_not_initialize(self):
        result = self.store.status()
        self.assertEqual((result["events"], result["cursor"]), (0, 0))
        self.assertFalse(self.db.exists())

    def test_lease_boundary_reopen_rules_and_workspace(self):
        store = self.store
        a, b, c = [store.create_task(name, "goal", "step")["id"] for name in "ABC"]
        store.create_task("Other", "goal", "step", "elsewhere")
        with patch("continuum_next.store.time.time", return_value=100):
            store.claim_task(a, lease_seconds=30, expected_revision=1)
            store.claim_task(b, lease_seconds=60, expected_revision=1)
            store.claim_task(c, expected_revision=1)
            store.finish_task(c, "ok", expected_revision=2)
        store.publish_rule("clock", "fixed", kind="business", scope="demo", reason="why",
                           source="note", version="a", conditions="local", expected_revision=0)
        anchor = store.audit()
        with patch("continuum_next.store.time.time", return_value=130):
            snap = store.status()
        self.assertEqual(snap["tasks"], dict(open=0, active=1, expired=1, done=1))
        self.assertEqual(snap["rules"], dict(published=1, retired=0))
        self.assertEqual((snap["events"], snap["cursor"]), (8, 9))
        self.assertEqual(store.audit(), anchor)
        self.assertNotIn("fixed", str(snap))
        self.assertIn("аренда истекла 1", render(snap))
        store.retire_rule("clock", "outdated", expected_revision=1)
        store.reopen_task(c, "more", "review", expected_revision=3)
        self.assertEqual(store.status()["rules"], dict(published=0, retired=1))
        self.assertEqual(store.status()["tasks"]["open"], 1)
        with self.assertRaises(PermissionError):
            Store(self.db, scope="lab").status("elsewhere")
