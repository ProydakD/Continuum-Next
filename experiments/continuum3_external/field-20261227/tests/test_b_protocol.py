"""Критические границы эксперимента B, без обращения к внешнему корпусу или ключу."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.arm_b.block import ARMS, run_block
from src.arm_b.clients import CLIENTS, CODE, diff, digest, execute
from src.arm_b.diagnostics import edge_cases, graph_checks, pack_oracle, page
from src.arm_b.recovery import PACKS, optimize, stock_plan
from src.arm_b.scoring import audit, cost, macro, verdict
from src.arm_b.trial import assignments, inputs, validate_attempts


def sample():
    return dict(family="local", event="mutation", split="dev", old_sha="x", new_sha="y",
                inputs=[dict(call="f", args=[i], kwargs={}) for i in range(4)])


def observer(_, side):
    return page(["a" if side == "before" else "A", "odd", "x", "y"])


def assignment():
    record = sample()
    plan = assignments("dev", {("local", "mutation"): record})
    row = next(r for r in plan if r["arm"] == "joint")
    evidence, metrics = run_block(record, "joint", observer, None)
    tests = {}
    for name in CLIENTS:
        left = execute(name, observer(None, "before"))[0]["value"]
        right = execute(name, observer(None, "after"))[0]["value"]
        tests[name] = dict(before=left, after=right, changed=left != right)
    return (dict(**row, status="ok", evidence=evidence, metrics=dict(**metrics, cache_setup_ms=1), attempt=1),
            dict(before=observer(None, "before"), after=observer(None, "after"), clients=tests))


class BProtocol(unittest.TestCase):
    def test_graphs_and_minimal_cost(self):
        graphs = graph_checks()
        self.assertEqual(graphs["worlds"], 343)
        self.assertGreater(graphs["pairwise_not_global"], 0)
        self.assertEqual(graphs["fixtures"]["alternatives"]["cost"], [4, 10])
        for goals in [[], ["route", "alias"], list(CLIENTS), ["cell0", "walk", "wire", "copy"]]:
            plan = optimize(goals, ("v1", "stage"))
            self.assertEqual(plan["plans"], pack_oracle(goals))
            self.assertEqual(plan["chosen"], plan["plans"][0]["checks"])

    def test_untouched_client_and_explicit_whole(self):
        row, key = assignment()
        ev = row["evidence"]
        self.assertFalse(audit([row], key)["critical"])
        self.assertNotIn("cell3", ev["fresh"])
        self.assertEqual(ev["actions"]["cell3"], "preserve")
        self.assertEqual(ev["actions"]["heading"], "preserve")
        self.assertEqual(ev["actions"]["copy"], "invalidate")
        self.assertTrue(ev["receipts"]["wire"]["whole"])
        self.assertEqual(ev["receipts"]["alias"]["reads"], [("items", 3, "value")])
        self.assertEqual(list(diff(True, 1)), [("*",)])

    def test_guards_and_negative_controls(self):
        outputs = {r["case"]: r for r in edge_cases()}
        self.assertEqual(outputs["branch"]["evidence"]["request_only"], ["route"])
        self.assertTrue(outputs["lost_event"]["evidence"]["fallback"])
        self.assertTrue(outputs["unknown"]["evidence"]["fallback"])
        self.assertTrue(outputs["incomplete"]["evidence"]["fallback"])
        self.assertTrue(outputs["environment"]["evidence"]["fallback"])
        self.assertEqual(outputs["dropped_key"]["evidence"]["actions"]["cell0"], "invalidate")
        for arm in ("bad", "receipt100", "literal"):
            row, key = assignment()
            row["arm"] = arm
            row["evidence"], row["metrics"] = run_block(sample(), arm, observer, None)
            row["metrics"]["cache_setup_ms"] = 1
            self.assertTrue(audit([row], key)["critical"])

    def test_nontransparent_instrument_runs_every_client(self):
        def branch_on_container(fetch):
            items = fetch()["items"]
            if type(items) is list:
                fetch(slot=2)
            return items[0]["value"]

        with patch.dict(CLIENTS, route=branch_on_container):
            ev, _ = run_block(sample(), "joint", observer, None)
        self.assertIn("nontransparent:route", ev["fallback"])
        self.assertEqual(ev["jobs"], ["all"])
        self.assertEqual(ev["fresh"].keys(), CLIENTS.keys())

    def test_bad_evidence_does_not_pass(self):
        row, key = assignment()
        tampered = deepcopy(row)
        tampered["evidence"]["actions"]["cell0"] = "preserve"
        self.assertIn("cell0", audit([tampered], key)["false_use"])
        tampered = deepcopy(row)
        tampered["evidence"]["plan"]["plans"][0]["cost"] = 1
        self.assertIn("invalid_repair", audit([tampered], key)["reasons"])
        tampered = deepcopy(row)
        tampered["evidence"]["fallback"] = ["missing_event"]
        self.assertIn("missing_fallback", audit([tampered], key)["reasons"])
        row["evidence"]["new_scope"]["snapshot"] = "other"
        with self.assertRaisesRegex(ValueError, "snapshot"):
            audit([row], key)

    def test_missing_cost_duplicate_and_retry(self):
        row, _ = assignment()
        planned = [{k: row[k] for k in ("family", "event", "session_id", "repeat", "arm")}]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_attempts(planned, [row, row])
        with self.assertRaisesRegex(ValueError, "uncompleted"):
            cost([])
        self.assertAlmostEqual(cost([dict(status="failed", metrics=dict(elapsed_ms=10)), row]),
                               row["metrics"]["elapsed_ms"] + 10)
        with self.assertRaisesRegex(ValueError, "uncompleted"):
            cost([dict(status="interrupted"), row])
        row["metrics"]["elapsed_ms"] += 1
        with self.assertRaisesRegex(ValueError, "incomplete"):
            cost([row])

    def test_no_answer_leakage_and_pairing(self):
        with self.assertRaisesRegex(ValueError, "answer"):
            inputs(dict(**sample(), oracle={}))
        self.assertNotIn("target_index", inputs(dict(**sample(), target_index=0)))
        plan = assignments("dev", {("local", "mutation"): sample()})
        self.assertEqual(len(plan), len(ARMS)*6)
        self.assertEqual(len({r["session_id"] for r in plan}), len(plan))
        for state in ("warm", "cold"):
            one, two = ([r["arm"] for r in plan if r["repeat"] == f"{state}-{i}"] for i in (1, 2))
            self.assertEqual(one, two[::-1])

    def test_equal_families_and_decisions(self):
        points = [dict(family="x", event="a", value=n) for n in (1, 2, 3)]
        points += [dict(family="y", event="b", value=0)]
        estimate = macro(points, lambda r: r["value"])
        self.assertEqual(estimate["macro"], 1)
        self.assertEqual(estimate["omit_family"], {"x": 0, "y": 2})
        effect = dict(per_family=dict(x=1, y=1, z=1), omit_family=dict(x=1, y=1, z=1),
                      winning_families=3, macro=.2)
        arms = {arm: dict(critical=0) for arm in ARMS}
        effects = {k: dict(all=effect) for k in ARMS}
        self.assertEqual(verdict(arms, effects, "graph"), "replicate")
        arms["joint"]["critical"] = 1
        self.assertEqual(verdict(arms, effects, "graph"), "reject")
        arms["graph"]["critical"] = 1
        self.assertEqual(verdict(arms, effects, "graph"), "blocked")

    def test_real_store_if_baseline_present(self):
        repo = (Path(__file__).resolve().parent / "../../../..").resolve()
        if not (repo / "continuum_next" / "store.py").is_file():
            self.skipTest("2.7.4 repository not present in the offline package")
        sys.path.insert(0, str(repo))
        self.addCleanup(sys.path.remove, str(repo))
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as scratch:
            plan = stock_plan(list(CLIENTS), "v0", (digest(CODE), "v1"), scratch)
        self.assertEqual(plan["chosen"], ["all"])
        self.assertEqual(plan["options"], sorted(PACKS))
        self.assertEqual(plan["bundle"]["would_clear"], 13)
