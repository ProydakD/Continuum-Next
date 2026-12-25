"""Независимые инварианты журнала и первичной серии."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .reference import Replay, digest, exercise
from .run import CONTEXT, IMPACT, SELECT, exact, open_example, put, withdraw
from .series import aggregate, effect
from .workloads import check_lock, prepare, projects, schedule


class JournalContract(unittest.TestCase):
    def setUp(self):
        self.journal = Replay()
        self.prefix = open_example()[:7]
        for request in self.prefix:
            self.journal.apply(request)

    def test_expired_and_alternate(self):
        self.journal.apply(withdraw(8, "o1"))
        rows = self.journal.query(SELECT)["rows"]
        self.assertEqual([r["reason"] for r in rows],
                         ["prerequisite", "prerequisite", None, None, "context", "missing"])
        self.assertEqual(self.journal.query(IMPACT)["keys"], ["pay", "ship"])
        self.assertTrue(self.journal.apply(self.prefix[0])["repeated"])
        self.assertEqual(self.journal.query(SELECT)["rows"], rows)
        self.journal.apply(put(9, "amount"))
        self.journal.apply(put(10, "amount"))
        self.journal.apply(withdraw(11, "o9"))
        self.assertEqual(self.journal.query(SELECT)["rows"][0]["basis"],
                         [dict(id="o2", rev=2), dict(id="o10", rev=10)])
        self.assertEqual(self.journal.query(SELECT | {"at": 8})["rows"], rows)

    def test_diamond_and_order(self):
        self.journal.apply(put(8, "top", ["pay", "ship"]))
        rows = self.journal.query(SELECT | dict(keys=["top", "date", "top"]))["rows"]
        self.assertEqual([x["rev"] for x in rows[0]["basis"]], [1, 2, 3, 8])
        self.assertEqual(rows[0], rows[2])
        self.assertEqual(rows[1]["basis"], [dict(id="o4", rev=4)])

    def test_changes_filters_and_conflicts(self):
        self.journal.apply(withdraw(8, "o1"))
        for opts in (dict(at=9), dict(at=-1), dict(after=4, at=3), dict(cursor=7)):
            self.assertEqual(self.journal.query(dict(op="changes", **opts)), dict(error="stale_cursor", rev=8))
        page = self.journal.query(dict(op="changes", after=2, at=7, limit=3))
        self.assertEqual(page, dict(rev=7, events=self.prefix[2:5], next=5))
        self.assertEqual(self.journal.query(dict(op="facts", key="amount", **CONTEXT))["rows"], [])
        self.assertEqual(self.journal.query(dict(op="history", key="amount", **CONTEXT))["rows"][0]["withdrawn"], 8)
        for event in [put(1, "date"), put(9, "pay"), put(9, "x", ["absent"]), withdraw(9, "o1")]:
            with self.assertRaises(ValueError):
                exercise(self.journal, event)

    def test_type_and_length_mismatch(self):
        self.assertEqual(exact([True], [1])[0]["index"], 1)
        self.assertEqual(exact([True], [True, False])[0]["index"], 2)


class Design(unittest.TestCase):
    def test_example(self):
        self.assertAlmostEqual(effect([(8, 10), (18, 20)]), 0.15147186257614298)

    def test_schedule(self):
        rows = list(projects("dev", 29, 12))
        self.assertEqual(len(set(tuple(r["profile"]) for r in rows)), 12)
        roster = [r["project"] for r in rows]
        order = list(schedule(roster, 29))
        self.assertEqual(len(order), 36)
        for project in roster:
            a, b, c = [row["order"] for row in order if row["project"] == project]
            self.assertEqual(a, b[::-1])
            self.assertEqual(c, a)

    def test_assignment_binding(self):
        with TemporaryDirectory() as folder, redirect_stdout(io.StringIO()):
            target = Path(folder)
            prepare(target, "dev", 13, 1)
            lock = digest(json.loads((target / "manifest.json").read_bytes()))
            rows, pairs = check_lock(target, lock)
            failures = [dict(project=pair["project"], repeat=pair["repeat"], branch=branch,
                             input_sha256=rows[0]["input_sha256"], failure={"code": "test"})
                        for pair in pairs for branch in pair["order"]]
            stats, = aggregate(rows, pairs, failures)
            self.assertIsNone(stats["a"])
            self.assertEqual(stats["a_missing"]["test"], stats["n"])
            for altered in (failures[:-1], failures + failures[:1]):
                with self.assertRaises(ValueError):
                    list(aggregate(rows, pairs, altered))
            (target / "pairs.json").write_bytes(b"[]\n")
            with self.assertRaises(ValueError):
                check_lock(target, lock)
