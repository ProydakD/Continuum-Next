"""Применение оснований в выборках и пересмотрах."""
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store


def observation(key, claim, env, **kwargs):
    return dict(kind="evidence", id=key, source=key, claim=claim, stance="supports",
                text="measured", version="src", conditions=env, **kwargs)


class Selection(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Store(Path(scratch.name) / "state.db", actor="tester")
        self.key = self.store.create_task("SLA", "test", "measure", version="v1")["id"]
        self.store.claim_task(self.key, expected_revision=1)

    def test_only_shared_environments_reach_transitive_basis(self):
        entries = [
            dict(kind="claim", id="A", text="calibration"),
            observation("a1", "A", "prod"), observation("a2", "A", "dev"), observation("a3", "A", "qa"),
            dict(kind="claim", id="B", text="probe", requires=["A"]),
            observation("b1", "B", "prod"), observation("b2", "B", "dev"),
            dict(kind="claim", id="C", text="first", requires=["B"]), observation("c", "C", "prod"),
            dict(kind="claim", id="D", text="second", requires=["A"]), observation("d", "D", "dev"),
        ]
        self.store.checkpoint_task(self.key, "more", "paired", expected_revision=2, entries=entries)
        for ids, expected in ((["C"], ["prod"]), (["D", "C"], ["prod", "dev"])):
            result = self.store.select(self.key, ids)
            a, b = result["basis"]
            self.assertEqual([e["conditions"] for e in a["evidence"]], expected)
            self.assertEqual([e["id"] for e in b["evidence"]], ["b1"])
            self.assertEqual([e["id"] for e in b["inapplicable"]], ["b2"])
        diagnostic = self.store.select(self.key, ["C"], conditions="dev")
        self.assertEqual(diagnostic["basis"][0]["evidence"][0]["id"], "a2")
