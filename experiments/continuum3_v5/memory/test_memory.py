"""Контрактные тесты на одноразовых реальных БД 2.7.2, без импорта других ветвей."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from continuum_next import IntegrityError, Store

from . import Journal


def put(event_id, key, *parents, **fields):
    row = dict(op="put", id=event_id, key=key, scope="shop", conditions="prod",
               version="v1", source="meter", source_version="r1", payload={"line": "🧪\n"})
    if parents:
        row.update(requires=list(parents))
    return {**row, **fields}


def withdraw(event_id, target):
    return dict(op="withdraw", id=event_id, target=target, reason="changed")


def select(journal, *keys, **opts):
    query = dict(op="select", scope="shop", version="v1", conditions="prod", keys=list(keys))
    return journal.query({**query, **opts})["rows"]


class JournalTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "shop.db"

    def test_strict_context_dependency_and_alternative(self):
        events = [put("a", "amount"), put("b", "amount", source="backup"),
                  put("t", "amount", conditions="test"), put("s", "shipping", "amount"),
                  put("p", "payment", "amount"), put("d", "date"),
                  put("j", "joint", "shipping", "payment")]
        impact = dict(op="impact", scope="shop", key="amount")
        with Journal(self.path) as j:
            for event in events:
                j.apply(event)
            self.assertEqual(j.query(impact), dict(rev=7, keys=["joint", "payment", "shipping"]))
            answers = select(j, "joint", "amount", "joint")
            self.assertEqual(answers[0], answers[2])
            self.assertEqual(answers[0], dict(key="joint", reason=None, action="use",
                             basis=[dict(id=k, rev=i) for i, k in [(1,"a"), (2,"b"), (4,"s"), (5,"p"), (7,"j")]]))
            j.apply(withdraw("w1", "a"))
            self.assertEqual(select(j, "amount")[0]["basis"], [dict(id="b", rev=2)])
            j.apply(withdraw("w2", "b"))
            rows = select(j, "joint", "amount", "date", "ghost")
            self.assertEqual([r["reason"] for r in rows], ["prerequisite", "context", None, "missing"])
            self.assertEqual([r["action"] for r in rows], ["recheck", "recheck", "use", "exclude"])
            self.assertEqual(select(j, "amount", conditions="test")[0]["action"], "use")
            j.apply(withdraw("w3", "t"))
            self.assertEqual(select(j, "amount")[0]["reason"], "withdrawn")
            self.assertEqual(j.query(impact)["keys"], ["joint", "payment", "shipping"])
            self.assertEqual(j.query({**impact, "at": 4})["keys"], ["shipping"])
            self.assertEqual(j.query({**impact, "scope": "unknown"})["keys"], [])
        with Journal(self.path) as j:
            self.assertEqual(select(j, "joint", at=7), [answers[0]])
            self.assertEqual(j.apply(events[0]), dict(rev=1, repeated=True))
            self.assertEqual(select(j, "joint")[0]["reason"], "prerequisite")
            j.apply(put("new", "amount"))
            self.assertEqual(select(j, "joint")[0]["basis"][-1], dict(id="new", rev=11))
            self.assertEqual(j.query(dict(op="audit")), dict(rev=11, ok=True))

    def test_pagination_scopes_and_history(self):
        events = [put("a", "amount"), put("b", "amount", scope="demo"),
                  withdraw("w", "a"), put("d", "date", version="git:unresolved")]
        with Journal(self.path) as j:
            self.assertEqual(j.query(dict(op="changes")), dict(rev=0, events=[], next=None))
            for i, event in enumerate(events, 1):
                self.assertEqual(j.apply(event), dict(rev=i, repeated=False))
            earlier = j.query(dict(op="changes", at=3, limit=1))
            self.assertEqual(earlier, dict(rev=3, events=events[:1], next=1))
            self.assertEqual(j.query(dict(op="changes", at=3, after=earlier["next"])),
                             dict(rev=3, events=events[1:3], next=None))
            for fields in [dict(at=5), dict(cursor=3), dict(after=4, at=3)]:
                self.assertEqual(j.query(dict(op="changes", **fields)), dict(rev=4, error="stale_cursor"))
            self.assertEqual(select(j, "amount", at=0)[0]["reason"], "missing")
            self.assertEqual(select(j, "date", version="git:unresolved")[0]["action"], "use")
            self.assertEqual(j.query(dict(op="history", key="amount", scope="shop"))["rows"],
                             [dict(event=events[0], rev=1, withdrawn=3)])
            self.assertEqual(j.query(dict(op="facts", at=2, scope="shop"))["rows"],
                             [dict(event=events[0], rev=1, withdrawn=None)])
            rows = j.query(dict(op="facts", version="v1", key="amount", source="meter"))["rows"]
            self.assertEqual(rows, [dict(event=events[1], rev=2, withdrawn=None)])
            rows[0]["event"]["payload"].clear()
            self.assertEqual(j.query(dict(op="history"))["rows"][1]["event"], events[1])
            self.assertEqual([r["seq"] for r in j.mapping()], [3, 6, 7, 8])
        self.assertEqual(j.metrics()["physical_events"], 8)
        self.assertEqual(j.metrics()["default_sync"], 2)
        with self.assertRaises(RuntimeError):
            j.query(dict(op="history"))

    def test_rejects_bad_links_and_id_collision_without_revision(self):
        with Journal(self.path) as j:
            j.apply(put("a", "amount", payload=1))
            j.apply(put("b", "amount", requires=[]))
            j.apply(withdraw("w", "b"))
            for event in [put("a", "amount", payload=True), put("b", "amount"),
                          put("f", "item", "amount", scope="demo"), put("s", "amount", "amount"),
                          put("p", "item", "amount", "amount"), withdraw("missing", "unknown"),
                          withdraw("w2", "b"), withdraw("w3", "w")]:
                with self.subTest(event=event), self.assertRaises(ValueError):
                    j.apply(event)
            self.assertEqual(j.query(dict(op="audit")), dict(rev=3, ok=True))

    def test_bulk_history_preserves_logical_ids_without_inventing_snapshots(self):
        events = [put(f"e{i}", f"k{i}") for i in range(19)]
        events += [withdraw("w", "e5"), put("other", "k0", scope="demo"), events[0]]
        with Journal(self.path) as j:
            replies = j.apply_history(events)
            self.assertEqual(replies[-1], dict(rev=1, repeated=True))
            self.assertEqual([r["rev"] for r in replies[:-1]], list(range(1, 22)))
            self.assertLess(j.metrics()["writes"]["checkpointed"], 21)
            with self.assertRaisesRegex(ValueError, "snapshot"):
                select(j, "k0", at=1)
        with Journal(self.path) as j:
            rows = select(j, *(f"k{i}" for i in range(19)))
            self.assertEqual(len([r for r in rows if r["action"] == "use"]), 18)
            self.assertEqual(rows[5]["reason"], "withdrawn")
            self.assertEqual(j.query(dict(op="history"))["rows"][5]["withdrawn"], 20)
            self.assertEqual(j.query(dict(op="changes", after=3, limit=8))["events"], events[3:11])
            self.assertEqual(j.query(dict(op="audit")), dict(rev=21, ok=True))

    def test_audit_does_not_trust_in_memory_map(self):
        with Journal(self.path) as journal:
            journal.apply(put("e", "amount"))
            # Нарушение условия единственного писателя только на тестовой копии.
            Store(self.path, actor="another").create_task("extra", "extra", "extra")
            with self.assertRaises(IntegrityError):
                journal.query(dict(op="audit"))

    def test_exit_at_native_commit(self):
        for phase, code in (("before", 71), ("after", 72)):
            path = self.path.with_name(phase + ".db")
            first, lost = put("e", "amount"), withdraw("w", "e")
            with Journal(path) as journal:
                journal.apply(first)
            cmd = [sys.executable, "-B", "-X", "utf8", "-m", __package__ + ".crash", str(path), phase]
            child = subprocess.run(cmd, input=json.dumps(lost), capture_output=True, encoding="utf-8")
            self.assertEqual(child.returncode, code, child.stderr)
            committed = phase == "after"
            with Journal(path) as j:
                prefix = [first, lost] if committed else [first]
                self.assertEqual(j.query(dict(op="changes"))["events"], prefix)
                self.assertEqual(j.query(dict(op="audit")), dict(rev=len(prefix), ok=True))
                self.assertEqual(select(j, "amount")[0]["action"], "recheck" if committed else "use")
                self.assertEqual(j.apply(lost), dict(rev=2, repeated=committed))
                self.assertEqual(j.query(dict(op="changes"))["events"], [first, lost])
                self.assertEqual(j.query(dict(op="audit")), dict(rev=2, ok=True))
