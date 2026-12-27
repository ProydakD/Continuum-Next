"""Переносимая регрессия для Store. Запуск: python capsule.py."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from continuum_next import Store

VERSION = "v0"
BATCHES = [
    [
        dict(kind="claim", text="x", id="r0", requires=[], alternatives=[]),
        dict(kind="evidence", id="r1", claim="r0", text="x", source="s0", stance="supports"),
        dict(kind="claim", text="x", id="r2", requires=["r0"], alternatives=[]),
        dict(kind="evidence", id="r3", claim="r2", text="x", source="s1", stance="supports",
             version="v4", conditions="v3"),
    ],
    [dict(kind="evidence", id="r4", claim="r0", text="x", source="s2", stance="supports",
          version="v5", conditions="v3")],
    [dict(kind="withdraw", reason="x", target="r4")],
]
FILTERS = [{}, dict(conditions="v3"), dict(conditions="v1"), dict(version="v6"),
           dict(conditions="v3", strict=True), dict(conditions="v7"), dict(version="v0")]
EXPECTED = [["recheck"] * 7, ["use", "use", "recheck", "recheck", "use", "recheck", "use"], ["recheck"] * 7]


class Replay(unittest.TestCase):
    def test_actions(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "lab.db"
            uid = Store(path, actor="start").create_task("demo", "test", "step", version=VERSION)["id"]
            for i, batch in enumerate(BATCHES):
                store = Store(path, actor=f"a{i}")
                store.claim_task(uid, expected_revision=1 + 2*i)
                store.checkpoint_task(uid, "step", "done", expected_revision=2 + 2*i,
                                      entries=batch, release=True)
                for query, action in zip(FILTERS, EXPECTED[i], strict=True):
                    with self.subTest(session=i, query=query):
                        packet = store.context(task_id=uid, for_use=True, **query)
                        item, = [c for c in packet["matches"][0]["claims"] if c["id"] == "r2"]
                        self.assertEqual(item["action"], action)


if __name__ == "__main__":
    unittest.main()
