import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store
from continuum_next.cli import execute, parser, render
from continuum_next.demo import export_scenario


class TaskDiff(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Path(work.name) / "demo.sqlite3"
        self.key = export_scenario(self.db)["task"]["id"]
        self.store = Store(self.db, actor="reader")

    def diff(self, start=5, end=7):
        return self.store.task_diff(self.key, from_revision=start, to_revision=end)

    def test_export_matches_fixed_handoffs_without_copying_notes(self):
        anchor = self.store.audit()
        args = parser().parse_args(["--db", str(self.db), "task-diff", self.key, "--from", "5", "--to", "7"])
        report = execute(args)
        self.assertEqual(report, self.diff())
        self.assertEqual(report["view"], "historical")
        self.assertEqual(report["unchanged_claims"], 1)
        self.assertEqual([row["id"] for row in report["claims"]], ["count", "match"])
        for side, revision in (("before", 5), ("after", 7)):
            packet = self.store.handoff(self.key, revision=revision)
            self.assertEqual(report[side]["head"], packet["task"]["head"])
            states = {c["id"]: c["state"] for c in packet["claims"]}
            for row in report["claims"]:
                self.assertEqual(row[side]["state"], states[row["id"]])
        self.assertIn("match: supported → needs_revalidation · зависит от: count", render(report))
        self.assertIn("sample (count): verified → stale · сверка №2", render(report))
        self.assertEqual([row["id"] for row in report["evidence"]], ["sample"])
        for text in ("В экспорте", "export.csv", "Пересчитать", "Bob"):
            self.assertNotIn(text, json.dumps(report, ensure_ascii=False))
        self.assertEqual(self.store.audit(), anchor)

    def test_creation_empty_interval_and_invalid_bounds(self):
        self.assertEqual(self.diff(5, 5)["claims"], [])
        self.assertEqual(self.diff(5, 5)["changed_fields"], [])
        new = self.diff(1, 3)["claims"]
        self.assertEqual(len(new), 3)
        self.assertTrue(all(c["before"] is None for c in new))
        for start, end in [(True, 5), (1, False), (0, 5), (5, 2), (1, 2**63), (1, None)]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                self.diff(start, end)
        with self.assertRaises(ConflictError):
            self.diff(1, 8)
        with self.assertRaises(KeyError):
            self.store.task_diff(self.key, "other", from_revision=1, to_revision=3)
        with self.assertRaises(PermissionError):
            Store(self.db, scope="other").task_diff(self.key, from_revision=1, to_revision=3)

    def test_replacing_one_source_does_not_inflate_claim_counts(self):
        store = self.store
        key = store.create_task("test", "prove", "go")["id"]
        store.claim_task(key, expected_revision=1)
        proof = dict(kind="evidence", id="first", claim="price", source="internal", text="one", stance="supports")
        store.checkpoint_task(key, "more", "test", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="price", text="fixed"), proof])
        store.checkpoint_task(key, "more", "test", expected_revision=3, release=False, entries=[
            dict(kind="withdraw", target="first", reason="old"), dict(proof, id="second", source="recount")])
        report = store.task_diff(key, from_revision=3, to_revision=4)
        self.assertEqual(report["claims"], [])
        self.assertEqual(report["unchanged_claims"], 1)
        first, second = report["evidence"]
        self.assertEqual((first["id"], first["after"]["state"]), ("first", "withdrawn"))
        self.assertEqual((second["id"], second["before"], second["after"]["state"]), ("second", None, "reported"))
        self.assertNotIn("recount", json.dumps(report))

    def test_contested_claim_can_change_its_opponent_without_changing_votes(self):
        def pair(name):
            return [dict(kind="claim", id=name, text="claim", alternatives=[] if name == "a" else ["a"]),
                    dict(kind="evidence", id=name + "1", source=name, claim=name, text="sample", stance="supports")]

        s = self.store
        key = s.create_task("test", "choose", "go")["id"]
        s.claim_task(key, expected_revision=1)
        s.checkpoint_task(key, "next", "obs", entries=pair("a") + pair("b"), expected_revision=2, release=False)
        removed = dict(kind="withdraw", target="b", reason="wrong")
        s.checkpoint_task(key, "next", "obs", entries=[removed] + pair("c"), expected_revision=3)
        result = s.task_diff(key, from_revision=3, to_revision=4)
        self.assertEqual([row["id"] for row in result["claims"]], ["a", "b", "c"])
        self.assertEqual(result["unchanged_claims"], 0)
        self.assertEqual([(edge["other"], edge["change"]) for edge in result["conflicts"] if edge["claim"] == "a"],
                         [("b", "removed"), ("c", "added")])
        self.assertIn("a: − b\na: + c", render(result))

    def test_round_trip_has_activity_and_task_scoped_cursor_bounds(self):
        store = self.store
        key = store.create_task("test", "prove", "go")["id"]
        store.claim_task(key, expected_revision=1)
        store.create_task("other", "prove", "go")
        store.finish_task(key, "yes", expected_revision=2)
        store.reopen_task(key, "recheck", "go", expected_revision=3)
        store.claim_task(key, expected_revision=4)
        report = store.task_diff(key, from_revision=1, to_revision=4)
        self.assertEqual(report["changed_fields"], [])
        self.assertEqual(report["journal_actions"], {"claimed": 1, "completed": 1, "reopened": 1})
        history = store.changes(report["before"]["updated_seq"], task_id=key, at_seq=report["after"]["updated_seq"])
        self.assertEqual([e["revision"] for e in history["events"]], [2, 3, 4])
        self.assertIn("reopened: 1", render(report))
        self.assertEqual(self.diff(5, 5)["journal_actions"], {})

    def test_only_one_pass_and_same_result_as_independent_prefixes(self):
        from continuum_next.task_diff import compare, snapshot

        with patch.object(self.store, "_decode", wraps=self.store._decode) as decode:
            self.diff(6, 7)
            self.assertEqual(decode.call_count, 7)
        with self.store._tx() as conn:
            snapshots = [snapshot(*self.store._read(conn, self.key, "lab", rev)) for rev in range(1, 8)]
        for i, start in enumerate(snapshots, 1):
            for j, end in enumerate(snapshots[i - 1:], i):
                result = self.diff(i, j)
                self.assertEqual(result, compare(start, end, None, result["journal_actions"]))
                self.assertEqual(sum(result["journal_actions"].values()), j - i)
