"""Проверки общего контракта, потери подтверждения и целостности SQL."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest

from . import Journal
from .recovery import probe


def put(number: int, key: str, *parents: str, **fields) -> dict:
    event = {"op": "put", "id": f"e{number}", "scope": "shop", "key": key, "version": "v1",
             "conditions": "prod", "source": "schema", "source_version": f"r{number}",
             "payload": {"value": number, "label": "проба"}}
    if parents:
        event["requires"] = list(parents)
    return event | fields


def withdraw(number: int, target: int) -> dict:
    return {"op": "withdraw", "id": f"w{number}", "target": f"e{target}", "reason": "changed"}


def select(*keys: str, **fields) -> dict:
    return {"op": "select", "scope": "shop", "version": "v1", "conditions": "prod",
            "keys": list(keys)} | fields


def basis(*revisions: int) -> list:
    return [{"id": f"e{rev}", "rev": rev} for rev in revisions]


class TestJournal(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "one.sqlite"

    def test_amount_restart_and_independent_ban(self):
        stream = [put(1, "amount"), put(2, "delivery", "amount"), put(3, "pay", "amount"),
                  put(4, "date"), put(5, "amount", conditions="dev"), put(6, "ban")]
        request = select("delivery", "pay", "date", "ban")
        impact = {"op": "impact", "scope": "shop", "key": "amount"}
        with Journal(self.path) as journal:
            for rev, event in enumerate(stream, 1):
                self.assertEqual(journal.apply(event), {"rev": rev, "repeated": False})
            before = journal.query(request)
            self.assertEqual([x["basis"] for x in before["rows"]],
                             [basis(1, 2), basis(1, 3), basis(4), basis(6)])
            self.assertEqual(journal.query(impact), {"rev": 6, "keys": ["delivery", "pay"]})
            self.assertEqual(journal.query(impact | {"at": 2})["keys"], ["delivery"])
            journal.apply(withdraw(7, 1))
            self.assertEqual([x["reason"] for x in journal.query(request)["rows"]],
                             ["prerequisite", "prerequisite", None, None])
        with Journal(self.path) as journal:
            self.assertEqual(journal.query(request | {"at": 6}), before)
            self.assertEqual(journal.query(request | {"cursor": 6}), {"rev": 7, "error": "stale_cursor"})
            self.assertEqual(journal.apply(withdraw(7, 1)), {"rev": 7, "repeated": True})
            self.assertEqual(journal.apply(stream[0]), {"rev": 1, "repeated": True})
            self.assertEqual(journal.query(select("amount"))["rows"][0]["reason"], "context")
            dev = journal.query(select("amount", conditions="dev"))["rows"][0]
            self.assertEqual(dev["basis"], basis(5))
            self.assertEqual([x["basis"] for x in journal.query(request)["rows"]],
                             [[], [], basis(4), basis(6)])
            self.assertEqual(journal.query({"op": "audit"}), {"rev": 7, "ok": True})

    def test_alternative_diamond_and_invalidation(self):
        request = select("top", "left", "missing")
        with Journal(self.path) as journal:
            journal.apply_batch([put(1, "root"), put(2, "left", "root"), put(3, "right", "root"),
                                 put(4, "top", "right", "left")])
            rows = journal.query(request)["rows"]
            self.assertEqual(rows[0]["basis"], basis(1, 2, 3, 4))
            self.assertEqual(rows[-1], {"key": "missing", "action": "exclude",
                                         "reason": "missing", "basis": []})
            rows[0]["basis"].clear()
            self.assertEqual(journal.query(request)["rows"][0]["basis"], basis(1, 2, 3, 4))
            journal.apply(put(5, "root", source="other"))
            self.assertEqual(journal.query(request)["rows"][0]["basis"], basis(1, 2, 3, 4, 5))
            journal.apply(withdraw(6, 1))
            self.assertEqual(journal.query(request)["rows"][0]["basis"], basis(2, 3, 4, 5))
            journal.apply(withdraw(7, 5))
            self.assertEqual(journal.query(request)["rows"][0]["reason"], "prerequisite")
            journal.apply(put(8, "root"))
            self.assertEqual(journal.query(request)["rows"][0]["basis"], basis(2, 3, 4, 8))
            self.assertEqual(journal.query({"op": "impact", "scope": "shop", "key": "root"}),
                             {"rev": 8, "keys": ["left", "right", "top"]})
            self.assertEqual(journal.query(select("root", scope="other"))["rows"][0]["action"], "exclude")
            self.assertEqual(journal.query(select("root", version="v2"))["rows"][0]["reason"], "context")

    def test_history_filters_and_paging(self):
        original = [put(1, "old"), put(2, "old", scope="other"), withdraw(3, 1)]
        with Journal(self.path) as journal:
            journal.apply_batch(original)
            page = journal.query({"op": "changes", "limit": 2})
            self.assertEqual(page, {"rev": 3, "events": original[:2], "next": 2})
            journal.apply(put(4, "new", source="api"))
            self.assertEqual(journal.query({"op": "changes", "at": page["rev"], "after": page["next"]}),
                             {"rev": 3, "events": original[2:], "next": None})
            for invalid in [{"after": 5}, {"after": 3, "at": 2}, {"at": 5}, {"cursor": 3}]:
                self.assertEqual(journal.query({"op": "changes"} | invalid),
                                 {"rev": 4, "error": "stale_cursor"})
            self.assertEqual(journal.query({"op": "history", "at": 0}), {"rev": 0, "rows": []})
            self.assertEqual(journal.query({"op": "history", "scope": "shop", "source": "schema"}),
                             {"rev": 4, "rows": [{"rev": 1, "event": original[0], "withdrawn": 3}]})
            self.assertEqual(journal.query({"op": "facts", "source_version": "r1"})["rows"], [])
            self.assertEqual(journal.query({"op": "facts", "scope": "shop", "at": 2})["rows"],
                             [{"rev": 1, "event": original[0], "withdrawn": None}])
            self.assertEqual(journal.query({"op": "facts", "key": "old"})["rows"],
                             [{"rev": 2, "event": original[1], "withdrawn": None}])

    def test_rollback_rejects_bad_batch_and_conflicting_replay(self):
        with Journal(self.path) as journal:
            journal.apply(put(1, "amount"))
            for invalid in (put(3, "missing", "unknown"), put(3, "loop", "loop"),
                            put(3, "amount", "other"), put(1, "renamed"), withdraw(3, 9),
                            put(3, "child", "amount", "amount"), put(3, "bad key"),
                            put(3, "large", payload="я" * 512), put(3, "infinite", payload=float("inf"))):
                with self.subTest(invalid=invalid):
                    with self.assertRaises(ValueError):
                        journal.apply_batch([put(2, "other"), invalid])
                    self.assertEqual(journal.query({"op": "changes"})["events"], [put(1, "amount")])
            journal.apply(withdraw(2, 1))
            with self.assertRaises(ValueError):
                journal.apply(withdraw(3, 1))
            self.assertEqual(journal.query({"op": "audit"}), {"rev": 2, "ok": True})

    def test_external_writer_and_snapshot(self):
        with Journal(self.path) as reader, Journal(self.path) as writer:
            writer.apply(put(1, "outcome"))
            req = select("outcome")
            self.assertEqual(reader.query(req)["rows"][0]["basis"], basis(1))
            writer.apply(withdraw(2, 1))
            self.assertEqual(reader.query(req | {"at": 1})["rows"][0]["basis"], basis(1))
            self.assertEqual(reader.query(req)["rows"][0]["reason"], "withdrawn")

    def test_deep_dependency_chain(self):
        n = 1100
        with Journal(self.path) as journal:
            journal.apply(put(1, "k1"))
            journal.apply_batch(put(i, f"k{i}", f"k{i - 1}") for i in range(2, n + 1))
            req = select(f"k{n}")
            self.assertEqual(len(journal.query(req)["rows"][0]["basis"]), n)
            journal.apply(withdraw(n + 1, 1))
            self.assertEqual(journal.query(req)["rows"][0]["reason"], "prerequisite")
            self.assertEqual(len(journal.query(req | {"at": n})["rows"][0]["basis"]), n)
            self.assertTrue(journal.query({"op": "audit"})["ok"])

    def test_tampering_detected_even_when_sqlite_is_valid(self):
        changes = ["UPDATE events SET digest=zeroblob(32) WHERE rev=1", "DELETE FROM edges",
                   "UPDATE observations SET version='v2'", "UPDATE nodes SET key='renamed' WHERE birth=1"]
        for i, change in enumerate(changes):
            path = self.path.with_name(f"check{i}.db")
            with self.subTest(change=change), Journal(path) as journal:
                journal.apply_batch([put(1, "parent"), put(2, "child", "parent")])
                self.assertTrue(journal.query({"op": "audit"})["ok"])
                db = sqlite3.connect(path)
                try:
                    db.execute(change)
                    db.commit()
                finally:
                    db.close()
                with self.assertRaisesRegex(ValueError, "audit: "):
                    journal.query({"op": "audit"})

    def test_process_interruption(self):
        for phase, code in [("before", 71), ("after", 72)]:
            path = self.path.with_name(phase + ".db")
            result = probe(path, phase)
            self.assertEqual(result["exit"], code)
            self.assertEqual(result["recovered"]["rev"], 5 if phase == "before" else 6)
            self.assertEqual(result["retry"], {"rev": 6, "repeated": phase == "after"})
            with Journal(path) as journal:
                self.assertEqual(journal.query({"op": "audit"}), {"rev": 6, "ok": True})
                current = journal.query(select("payment", "delivery", "date", "ban"))["rows"]
                self.assertEqual([r["basis"] for r in current], [[], [], basis(4), basis(5)])
