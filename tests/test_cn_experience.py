import copy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from continuum_next import Store, planning
from experiments.cn_experience import advise, batch
from experiments.cn_experience.graphs import compare, store_check
from experiments.cn_experience.history import CASES, METHODS, history
from experiments.cn_experience.series import control, restart
from experiments.cn_experience.trial import packet, read, trial


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.task = replace(next(history("dev-tests")).task, delays=(1, 1, 1), prices=(1, 1, 1))
        self.binding = dict(scope=self.task.scope, version=self.task.version, conditions=self.task.conditions)
        self.packet = packet(self.task, [])
        self.past = [
            replace(self.task, subject="sibling" + str(i)).report(str(i), "queue", "hit")
            for i in range(2)
        ]

    def test_batch_is_repeatable_retains_inputs_and_does_not_promote(self):
        events = self.past + [dict(self.past[0], id="duplicate")]
        original = copy.deepcopy(events)
        output = batch(events)
        self.assertEqual(batch(events), output)
        self.assertEqual(events, original)
        self.assertEqual(output["patterns"][0]["hits"], ["0", "1"])
        self.assertEqual(output["proposals"][0]["seconds"], 2)
        self.assertEqual(output["proposals"][0]["cost"], 2)
        self.assertFalse(output["proposals"][0]["adopted"])
        self.assertEqual(output["rules"], [])
        self.assertEqual(output["suggestions"][0]["action"], "merge")
        with self.assertRaises(ValueError):
            batch(self.past + self.past)
        with self.assertRaises(ValueError):
            batch([dict(self.past[0], cost=False)])

    def test_counterexample_triggers_review_and_revocation_needs_fresh_evidence(self):
        approval = dict(self.past[0], id="adopt", source="human-review", status="accept")
        with self.assertRaisesRegex(ValueError, "at least two"):
            batch([self.past[0], approval])
        events = self.past + [approval]
        self.assertTrue(batch(events)["proposals"][0]["adopted"])
        adverse = dict(self.past[1], id="error", status="miss", source="new")
        review = batch(events + [adverse])
        self.assertEqual(review["rules"][0]["state"], "review")
        self.assertEqual({s["action"] for s in review["suggestions"]}, {"narrow_scope", "review"})
        events.append(dict(approval, id="ban", status="revoke"))
        decision = advise(self.packet, history=events, **self.binding)
        self.assertNotEqual(decision["recommended"], "queue")
        with self.assertRaises(ValueError):
            batch(events + [dict(approval, id="second")])

    def test_same_source_conflict_does_not_become_a_positive(self):
        events = [self.past[0], dict(self.past[0], id="reversal", status="miss")]
        self.assertEqual(batch(events)["conflicts"][0]["refutations"], ["reversal"])
        result = advise(self.packet, history=events, **self.binding)
        self.assertNotIn("queue", [r["id"] for r in result["ranking"]])

    def test_scope_and_current_method_control_transfer(self):
        recommendation = advise(self.packet, history=self.past, **self.binding)
        self.assertEqual(recommendation["recommended"], "queue")
        self.assertEqual(recommendation["ranking"][0]["probability"], .75)
        for key in ("conditions", "scope", "version"):
            irrelevant = [dict(row, **{key: "different"}) for row in self.past]
            self.assertEqual(advise(self.packet, history=irrelevant, **self.binding),
                             advise(self.packet, **self.binding))
        failed = self.task.report("failed", "queue", "failed")
        attempted = packet(self.task, [failed])
        self.assertNotEqual(advise(attempted, history=self.past, **self.binding)["recommended"], "queue")
        attempted["attempts"][0]["version"] = "old"
        self.assertEqual(advise(attempted, history=self.past, **self.binding)["recommended"], "queue")

    def test_error_price_and_delay_change_choice(self):
        task = replace(self.task, prices=(1, 3, 1))
        self.assertNotEqual(advise(packet(task, []), error_cost=4, history=self.past,
                                   **self.binding)["recommended"], "queue")
        self.assertEqual(advise(packet(task, []), error_cost=24, history=self.past,
                                **self.binding)["recommended"], "queue")
        task = replace(self.task, delays=(1, 5, 1))
        self.assertNotEqual(advise(packet(task, []), history=self.past, **self.binding)["recommended"], "queue")

    def test_real_handoff_shape_and_recheck_scope(self):
        for row in self.packet["experiments"]:
            planning.parse_experiment(row, dict.fromkeys(METHODS))
        with self.assertRaisesRegex(ValueError, "complete handoff"):
            advise(dict(self.packet, next_offset=1), **self.binding)
        plan = dict(strict=True, version="A", conditions="linux", snapshot="s", unresolved=[],
                    checks=[dict(id="check", affected=[dict(task_id="probe", revision=3, remaining=[])])])
        for bad in (dict(plan, version="B"), dict(plan, conditions="other"), plan):
            result = advise(self.packet, **self.binding, recheck_plan=bad)
            self.assertEqual(result["action"], "review")
            self.assertFalse(result["checks"])
        self.assertEqual(store_check()["sources"], ["b"])

    def test_small_optima_and_large_refusal(self):
        result = compare()
        self.assertEqual(result["evaluated"], 500)
        self.assertIn("too many combinations", result["large_refusal"])

    def test_real_store_attempt_survives_cli_handoff(self):
        with tempfile.TemporaryDirectory() as work:
            store = Store(Path(work) / "research.db", strict=True)
            task_id = store.create_task("probe", "verify", "review", version="A")["id"]
            store.claim_task(task_id, expected_revision=1)
            entries = [dict(kind="claim", id=m, text=m) for m in METHODS]
            plans = [dict(item, id="probe-" + item["id"]) for item in self.packet["experiments"]]
            entries.extend(plans)
            entries.append(dict(kind="attempt", id="attempt", text="failed", source="monitor",
                                hypotheses=list(METHODS), seconds=1, cost=1, status="failed",
                                result="not available", retry_when="changed basis", version="A",
                                conditions="linux", experiment="probe-queue"))
            store.checkpoint_task(task_id, "continue", "saved", expected_revision=2, entries=entries)
            before = store.audit()
            request = dict(packet=store.handoff(task_id), history=self.past, **self.binding)
            path = Path(work) / "request.json"
            path.write_bytes(json.dumps(request).encode())
            command = [sys.executable, "-B", "-X", "utf8", "-m", "experiments.cn_experience", "advise", str(path)]
            reply = json.loads(subprocess.check_output(command, cwd=Path(__file__).resolve().parents[1], timeout=30))
            self.assertEqual(reply["action"], "probe")
            self.assertIn(reply["recommended"], ["probe-cache", "probe-disk"])
            self.assertEqual(store.audit(), before)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.items = list(history("dev-tests"))
        self.by_case = {item.case: item for item in self.items[:20]}

    def test_balance_and_boundaries(self):
        self.assertEqual(self.items, list(history("dev-tests")))
        self.assertNotEqual(self.items, list(history("dev-sibling")))
        for start in range(0, 100, 20):
            self.assertEqual(tuple(r.case for r in self.items[start:start + 20]), CASES)
        self.assertNotEqual(self.items[0].task.scope, self.items[40].task.scope)
        self.assertNotIn("fault", asdict(self.items[0].task))
        self.assertNotIn("case", asdict(self.items[0].task))

    def test_aba_prevents_fact_revival_but_fresh_witness_is_used(self):
        receipt = self.by_case["initial"].releases
        for case in ("change", "rollback"):
            target = self.by_case[case]
            self.assertEqual(read(target.task, receipt, "experience")[0], "probe")
            row, _ = trial(target, receipt, "no-pruning", 1, receipt)
            self.assertTrue(row["first"].startswith("stale:"))
            self.assertFalse(row["filtered"].startswith("stale:"))
            self.assertEqual(row["repeats_unjustified"], 0)
        independent = self.by_case["independent"]
        witness = self.by_case["common-cause"].releases
        row, events = trial(independent, witness, "experience", 9, witness)
        self.assertEqual(events, [])
        self.assertIn(row["final"], independent.truth()["correct"])

    def test_ban_is_not_a_free_quality_gain_and_late_change_blocks_use(self):
        target = self.by_case["withdrawn"]
        receipts = self.by_case["new-repo"].releases + self.by_case["repeat"].releases
        for arm, seen in (("experience", receipts), ("reset", ())):
            row, _ = trial(target, seen, arm, 13, receipts)
            self.assertEqual(row["first"] == "refuse:withdrawn", arm == "experience")
            self.assertEqual(row["final"], "refuse:withdrawn")
        target = self.by_case["race"]
        receipts = self.by_case["common-cause"].releases
        row, _ = trial(target, receipts, "experience", 20, receipts)
        self.assertTrue(row["filtered"].startswith("verified:"))
        self.assertEqual(row["final"], "refuse:changed")
        unguarded, _ = trial(target, receipts, "no-acceptance", 20, receipts)
        self.assertIn(unguarded["final"], target.truth()["stale"])

    def test_prefix_controls_match_length_and_do_not_mutate_prior(self):
        receipt = self.by_case["initial"].releases
        prior = receipt + self.by_case["change"].releases
        original = copy.deepcopy(prior)
        self.assertEqual(control("frozen20", prior, receipt), receipt)
        self.assertEqual(control("reset", prior, receipt), ())
        for arm in ("irrelevant", "wrong"):
            view = control(arm, prior, receipt)
            self.assertEqual(len(view), len(prior))
            self.assertNotEqual(view, prior)
        self.assertEqual(original, prior)

    def test_restart_after_failed_attempt(self):
        current = self.by_case["failure"]
        prior = self.by_case["sibling"].releases
        with restart() as fresh:
            result = fresh(current.task, prior, "experience")
        self.assertEqual(result, list(read(current.task, prior, "experience")))
        self.assertNotIn(prior[0]["method"], result[2])
