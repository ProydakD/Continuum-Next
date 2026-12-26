"""Контроли независимого SQL: ревизии, отзыв, кэш, FTS и полнота выдачи."""

from pathlib import Path
import sqlite3
import tempfile
import unittest

from experiments.continuum3_v6.oracle import Journal as Reference
from experiments.continuum3_v6.sql import Journal, SearchIndex
from experiments.continuum3_v6.sql.storage import encode


COORDINATES = dict(scope="order", version="v1", conditions="prod")


def put(key, *parents):
    return dict(op="put", id=key, key=key, source="probe", source_version="r1",
                payload={"text": key}, requires=list(parents), **COORDINATES)


def withdraw(key):
    return dict(op="withdraw", id="w-" + key, target=key, reason="changed")


def select(*keys):
    return dict(op="select", keys=list(keys), **COORDINATES)


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "journal.db"
        self.journal = self.enterContext(Journal(self.path))

    def test_exact_transaction_and_replay(self):
        db = self.journal.db
        commands = []
        db.set_trace_callback(commands.append)
        event = put("n")
        self.assertEqual(self.journal.apply(event), {"rev": 1, "repeated": False})
        self.assertEqual(self.journal.apply(event), {"rev": 1, "repeated": True})
        for invalid in [dict(event, payload="changed"), put("d", "missing"), put("x", "x"),
                        put("d", "n", "n"), dict(withdraw("n"), reason="x\0y")]:
            with self.assertRaises(ValueError):
                self.journal.apply(invalid)
            self.assertFalse(db.in_transaction)
        db.set_trace_callback(None)
        self.assertEqual(commands.count("COMMIT"), 1)
        self.assertEqual(self.journal.query({"op": "audit"}), {"rev": 1, "ok": True})
        self.assertEqual(self.journal.query({"op": "changes"})["events"], [event])
        self.assertEqual(self.journal.search("missing", **COORDINATES), [])

    def test_cache_current_external_and_historical(self):
        j = self.journal
        for event in [put("a"), put("b", "a"), put("c", "a"), put("d", "b", "c"), put("f")]:
            j.apply(event)
        request = select("d", "f")
        original = j.query(request)
        self.assertEqual([e["id"] for e in original["rows"][0]["basis"]], list("abcd"))
        original["rows"][0]["basis"].clear()
        self.assertEqual(len(j.query(request)["rows"][0]["basis"]), 4)
        self.assertEqual(j.cache_info()["hits"], 2)
        j.apply(withdraw("a"))
        self.assertEqual(j.cache_info()["invalidations"], 1)
        self.assertEqual(j.query(request)["rows"][0]["reason"], "prerequisite")
        self.assertEqual(j.cache_info()["hits"], 3)
        self.assertEqual(j.query(dict(request, at=5))["rows"][0]["action"], "use")
        self.assertEqual(j.cache_info()["historical"], 2)
        with Journal(self.path) as other:
            other.apply(dict(put("a"), id="alt", source="new", source_version="r2"))
        self.assertEqual(j.query(dict(request, cursor=6)), {"rev": 7, "error": "stale_cursor"})
        self.assertEqual(j.cache_info()["external"], 2)
        self.assertEqual(j.query(request)["rows"][0]["basis"][-1]["id"], "alt")
        for field in ("version", "conditions"):
            self.assertEqual(j.query(request | {field: "other"})["rows"][0]["reason"], "context")
        self.assertEqual(j.query({"op": "facts", "source": "new"})["rows"][0]["rev"], 7)
        self.assertEqual(j.query({"op": "facts", "source_version": "r2", "at": 6})["rows"], [])

    def test_all_prefixes_against_spec(self):
        reference = Reference()
        for event in [put("a"), put("b", "a"), put("c", "a", "b"), withdraw("a"),
                      dict(put("a"), id="a2", conditions="staging"), put("a")]:
            self.assertEqual(self.journal.apply(event), reference.apply(event))
        for rev in range(7):
            for query in [select("b", "m", "a", "c"), dict(op="impact", key="a", scope="order"),
                          dict(op="history"), dict(op="facts"), dict(op="changes", after=1, limit=2)]:
                cmd = dict(query, at=rev)
                self.assertEqual(self.journal.query(cmd), reference.query(cmd))

    def test_audit_checks_indexes_and_chain(self):
        j = self.journal
        j.apply(put("x"))
        j.db.execute("UPDATE observations SET source='changed'")
        with self.assertRaises(ValueError):
            j.query({"op": "audit"})
        j.db.execute("UPDATE observations SET source='probe'")
        j.db.execute("INSERT INTO documents(documents,rowid,body) SELECT 'delete',rev,body FROM events")
        with self.assertRaises(sqlite3.DatabaseError):
            j.query({"op": "audit"})
        j.db.execute("INSERT INTO documents(documents) VALUES('rebuild')")
        j.db.execute("UPDATE events SET digest=zeroblob(32)")
        with self.assertRaises(ValueError):
            j.query({"op": "audit"})

    def test_bm25_closure_after_reopen(self):
        entries = [put("base"), dict(put("rate", "base"), payload="округление")]
        for event in entries:
            self.journal.apply(event)
        self.journal.close()
        with Journal(self.path, cache_size=0) as j:
            self.assertEqual(j.search('"округление!*', **COORDINATES), entries)
            self.assertEqual(j.search("округление", max_records=1, **COORDINATES), [])
            self.assertEqual(j.search("округление", **dict(COORDINATES, version="v2")), [])
            j.apply(withdraw("base"))
            self.assertEqual(j.search("округление", **COORDINATES), [])
            self.assertEqual(j.cache_info()["size"], 0)
            self.assertGreater(j.cache_info()["disabled"], 0)


def record(name, **override):
    return dict(id=name, rev=2, source="src/bill.js", field="rate", version="v1",
                env="prod", run=name, session="current", requires=[], active=True,
                text="ставка") | override


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "search.db"
        self.index = self.enterContext(SearchIndex(self.path))
        self.query = dict(source="src/bill.js", field="rate", version="v1",
                          env="prod", text="ставка", need=2)

    def test_run_identity_and_status(self):
        events = [record("p", field="rule"), record("x", requires=["p"]), record("dup", run="x"),
                  record("env", env="test"), record("version", version="v2"),
                  record("retired", active=False), record("broken", requires=["missing"])]
        s = self.index
        s.build(events)
        self.assertEqual(s.choose(self.query), [])
        self.assertEqual(s.choose(self.query, "hybrid"), [])
        self.assertTrue(s.choose(self.query, "no_run"))
        self.assertTrue(s.choose(self.query, "no_status"))
        self.assertTrue(s.choose(self.query, "no_links"))
        self.assertEqual(s.snapshot(), events)
        self.assertGreater(s.metrics()["queries"], 0)

    def test_complete_sets_and_stale_cross_connection(self):
        events = [record("p", field="rule"), record("x", requires=["p"]),
                  record("y", requires=["p"])]
        s = self.index
        s.build(events)
        limit = len(encode(events).encode())
        self.assertEqual(s.choose(self.query, max_bytes=limit - 1), [])
        self.assertEqual(s.choose(self.query, max_records=2), [])
        ids = s.choose(self.query, max_bytes=limit)
        self.assertEqual(ids, ["p", "x", "y"])
        self.assertEqual(s.read(ids), events)
        with SearchIndex(self.path) as other:
            other.withdraw("p")
        with self.assertRaisesRegex(ValueError, "stale selection"):
            s.read(ids)
        self.assertEqual(s.choose(self.query), [])
        s.put(events[0])
        self.assertEqual(s.read(s.choose(self.query)), events)
        s.put(dict(events[1], requires=["invalid"]))
        self.assertEqual(s.choose(self.query), [])

    def test_fts_change_and_minimal_support(self):
        s = self.index
        s.build([record("a", text="other"), record("b", text="other", requires=["a"]),
                 record("c", text="other")])
        self.assertEqual(s.choose(self.query, "bm25"), [])
        s.put(record("c"))
        self.assertEqual(s.choose(self.query, "bm25"), ["c"])
        self.assertEqual(s.choose(self.query, "hybrid"), ["a", "c"])
        s.put(record("c", text="new"))
        self.assertEqual(s.choose(self.query, "bm25"), [])
        self.assertEqual(s.choose(dict(self.query, text="new"), "bm25"), ["c"])
        self.assertEqual(s.choose(dict(self.query, need=1)), ["a"])
        self.assertEqual(s.candidates(self.query), s.snapshot())
        self.assertEqual(s.metrics()["generation"], 3)
        with self.assertRaises(KeyError):
            s.read(["absent"])
