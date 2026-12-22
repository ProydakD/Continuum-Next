"""Проверка контракта M на временном Store и искажённых копиях квитанций."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from continuum_next import Store

from . import run
from .adapter import (Graph, append_pair, check_receipt, encode, read_changes, read_pairs, receipt)


class TraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trace = run()
        cls.steps = {r["name"]: r for r in cls.trace["main"]["steps"]}

    def test_selective_recovery(self):
        self.assertEqual(self.steps["A-reviewed"]["unavailable"], ["A", "C"])
        self.assertEqual(self.steps["A-repeat"]["new_events"], 0)
        self.assertEqual(self.steps["A-partial"]["measurements"], ["read.A"])
        self.assertEqual(self.steps["A-recovered"]["measurements"], ["read.C"])
        self.assertEqual(self.steps["B-recovered"]["measurements"], ["read.B", "read.C"])
        self.assertEqual(self.steps["B-recovered"]["copies"], ["copy.A", "copy.B"])
        self.assertEqual(self.steps["small-budget"]["unavailable"], ["C"])
        self.assertEqual(self.steps["local-restored-bytes"]["unavailable"], ["A", "C"])
        self.assertEqual(self.steps["other-does-not-retire-main"]["unavailable"], [])
        self.assertTrue(self.trace["main"]["before_action"])
        self.assertFalse(self.trace["main"]["before_accept"])

    def test_each_main_snapshot_is_addressed_in_its_prefix(self):
        events = check_receipt(self.trace["main"]["receipt"])
        for step in self.steps.values():
            snap = step["snapshot"]
            prefix = events[:step["seq"]]
            addresses = {(e["task_id"], e["revision"]): e["digest"] for e in prefix}
            audit = dict(workspace="lab", tasks=len({e["task_id"] for e in prefix}),
                         events=len(prefix), anchor=snap["anchor"])
            check_receipt(dict(audit=audit, events=prefix))
            for row in snap["nodes"].values():
                ref = row["ref"]
                self.assertEqual(addresses[ref["task_id"], ref["revision"]], ref["head"])
                self.assertEqual(addresses[ref["rule_id"], ref["rule_revision"]], ref["rule_head"])
                self.assertEqual(row["value"] is None, row["action"] != "use")

    def test_origin_guard_and_alternatives(self):
        conflict = self.trace["conflict"]
        rows = conflict["contested"]["nodes"]
        self.assertEqual((rows["A"]["origin_action"], rows["A"]["rule_action"]), ("recheck", "use"))
        self.assertEqual(rows["C"]["action"], "recheck")
        self.assertEqual(conflict["stale_copy"]["nodes"]["C"]["reasons"], ["stale_link:A"])
        steps = self.trace["alternative"]["steps"]
        self.assertEqual([s["active"] for s in steps], [["A", "mirror"]] * 2 + [["mirror"]] * 2 + [[], []])
        self.assertEqual([s["action"] for s in steps], ["use"] * 4 + ["recheck"] * 2)

    def test_cursor_and_corrupted_receipts(self):
        history = self.trace["history"]
        self.assertEqual(history["tail_sequences"], [101, 102, 103, 104])
        valid = history["receipt"]
        events = check_receipt(valid)
        with self.assertRaisesRegex(ValueError, "anchor"):
            check_receipt(valid, anchor="f" * 64)
        for shortened in (events[:100], events[1:], events[:99] + events[100:], [events[1], events[0], *events[2:]]):
            with self.assertRaises(ValueError):
                check_receipt(dict(valid, events=shortened))
        edited = deepcopy(valid)
        edited["events"][100]["payload"]["title"] = "other"
        with self.assertRaisesRegex(ValueError, "chain"):
            check_receipt(edited)
        wrong = Mock()
        wrong.changes.return_value = dict(events=events[:100], next_seq=99, workspace="lab", has_more=True)
        with self.assertRaisesRegex(ValueError, "cursor"):
            read_changes(wrong)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_recheck_exact_references_and_transitive_sources(self):
        graph = Graph(self.root)
        graph.seed(quantity_format="str", divisor=7)
        initial = graph.snapshot()
        changed = deepcopy(initial)
        changed["nodes"]["B"]["ref"]["rule_revision"] = True  # True == 1 в Python
        self.assertFalse(graph.fresh(changed))
        self.assertFalse(graph.fresh(initial, keys=[]))
        path = graph.folder("main") / "D.json"
        path.rename(path.with_suffix(".missing"))
        self.assertTrue(graph.fresh(initial))
        self.assertFalse(graph.fresh(initial, keys=["D"]))
        graph.change("A", {"format": "int"}, confirm=False)
        self.assertFalse(graph.fresh(initial))
        self.assertTrue(graph.fresh(initial, keys=["B"]))
        with self.assertRaises(ValueError):
            graph.snapshot(max_bytes=1024)
        with self.assertRaises(ValueError):
            graph.change("B", {"divisor": False})
        with self.assertRaisesRegex(ValueError, "environment"):
            graph.snapshot(environment=None)

    def test_project_rules_exact_limit_and_truncated_snapshot(self):
        graph = Graph(self.root)
        graph.seed()
        store = graph.open(actor="extra")
        source, = store.project_rules(key="A")["rules"]
        origin = source["origin"]
        for i in range(17):
            store.publish_rule(f"other.{i}", source["text"], scope=source["scope"], kind="business",
                               reason="Контроль размера выдачи", source="A", sha256=source["sha256"],
                               conditions="prod", origin_task=origin["task_id"], origin_evidence=origin["evidence"],
                               expected_revision=0)
        first = store.project_rules()
        self.assertEqual(len(first["rules"]), 20)
        self.assertEqual(first["before_seq"], first["rules"][-1]["seq"])
        last = store.project_rules(before_seq=first["before_seq"])
        self.assertEqual([r["key"] for r in last["rules"]], ["A"])
        self.assertIsNone(last["before_seq"])
        self.assertEqual(store.project_rules(limit=100)["rules"], first["rules"] + last["rules"])
        with self.assertRaises(ValueError):
            store.project_rules(limit=101)
        with self.assertRaisesRegex(ValueError, "incomplete rule list"):
            graph.snapshot()

    def test_separate_clean_forks_change_only_one_input(self):
        graph = Graph(self.root / "base")
        graph.seed()
        initial = graph.snapshot()
        for key, value in (("A", {"format": "str"}), ("B", {"divisor": 7})):
            with self.subTest(key=key):
                copy = graph.backup(self.root / key)
                self.assertEqual(copy.snapshot(), initial)
                copy.change(key, value)
                cut = copy.snapshot()
                self.assertEqual({k for k, r in cut["nodes"].items() if r["action"] != "use"}, {key, "C"})
                copy.recover()
                restored = copy.snapshot()
                self.assertEqual(restored["nodes"][key]["value"], value)
                self.assertEqual({k for k, r in restored["nodes"].items()
                                  if r["ref"] != initial["nodes"][k]["ref"]}, {key, "C"})
                self.assertTrue(copy.fresh(restored))
                self.assertFalse(copy.fresh(initial))
                self.assertEqual(graph.snapshot(), initial)

    def test_private_history_fence_and_changed_task(self):
        store = Store(self.root / "history.sqlite3", strict=True)
        pair = dict(scope=dict(project="P", source="q", version="v1", environment="lab"),
                    rows=[dict(id=f"x{i}", x=dict(a=i, b=0, exempt=True), y=i) for i in range(2)])
        ref = append_pair(store, pair)
        hidden = deepcopy(pair)
        hidden["rows"][1]["id"] = "not-for-reader"
        other = append_pair(store, hidden)
        visible = read_pairs(store, [ref], through_seq=other["seq"])
        self.assertEqual(visible, [pair])
        self.assertNotIn("not-for-reader", encode(visible))
        self.assertEqual(read_pairs(store, [], through_seq=other["seq"]), [])
        for refs in ([ref, ref], [other], [dict(other, seq=ref["seq"])], [dict(ref, head=other["head"])]):
            with self.assertRaises(ValueError):
                read_pairs(store, refs, through_seq=ref["seq"])
        with self.assertRaises(ValueError):
            append_pair(store, dict(pair, calibration="hidden"))
        store.reopen_task(ref["task_id"], "Правка", "Проверка", expected_revision=ref["revision"])
        with self.assertRaisesRegex(ValueError, "changed"):
            read_pairs(store, [ref], through_seq=ref["seq"])

    def test_reject_dependent_pair_with_legitimate_task_id(self):
        store = Store(self.root / "history.sqlite3", strict=True)
        key = store.create_task("pair", "Опыты", "Замер", version="p1")["id"]
        store.claim_task(key, expected_revision=1)
        scope = dict(project="p", source="A", environment="prod", version="v1")
        entries = []
        for i in range(2):
            entries.append(dict(kind="claim", id=f"reading.{i}", text=encode(scope),
                                requires=["reading.0"] if i else []))
            entries.append(dict(kind="evidence", id=f"row.{i}", claim=f"reading.{i}", stance="supports",
                                source="A", conditions="prod", version="v1",
                                text=encode(dict(id=str(i), x=dict(a=i, b=0), y=i))))
        task = store.finish_task(key, "Готово", expected_revision=2, entries=entries,
                                 conclusions=["reading.0", "reading.1"])
        ref = dict(task_id=key, revision=3, seq=task["updated_seq"], head=task["head"])
        with self.assertRaisesRegex(ValueError, "dependent"):
            read_pairs(store, [ref], through_seq=ref["seq"])

    def test_sequence_gaps_in_one_workspace(self):
        store = Store(self.root / "mixed.sqlite3", strict=True)
        for ws in ("lab", "other", "lab", "lab"):
            store.create_task("t", "test", "check", workspace=ws)
        events = read_changes(store, limit=1)
        self.assertEqual([e["seq"] for e in events], [1, 3, 4])
        prefix = events[:2]
        self.assertEqual(check_receipt(receipt(store, prefix, limit=1), prefix), events)
        self.assertEqual(read_changes(store, after_seq=4), [])
        with self.assertRaises(ValueError):
            read_changes(store, limit=101)
