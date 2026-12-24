"""Автономные, искусственно составленные квитанции. Без генератора, судьи и продукта."""
from __future__ import annotations

import gzip
import hashlib
from pathlib import Path
import tempfile
import unittest

from experiments.cn_trials import HISTORIES, STRATEGIES, digest, wire
from experiments.cn_trials.audit import COMPARISONS
from experiments.cn_trials.metrics import measure, report
from experiments.cn_trials.statistics import _payback, effect, project_draws


class LedgerTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        files = {"module.py": "a" * 64}
        self.plan = dict(series="development", projects=["p"], steps=3, strategies=STRATEGIES, histories=HISTORIES,
                         snapshot_hash=digest(files), files=files, comparisons=COMPARISONS, repeat=1, window=8,
                         level="synthetic", bootstrap_seed=270, bootstrap_draws=10_000)
        self.records = {name: [] for name in ("inputs", "assignments", "judge", "trials")}
        for step in (1, 2, 3):
            task = dict(project="p", step=step, task=f"p.{step}", family="gauge", authorized=True, conditions="x",
                        version="1", scope="p", order=["a", "b"], prices=dict(a=1, b=1), delays=dict(a=1, b=1),
                        limits=dict(calls=1, seconds=1, cost=1, risk=0), external=[], shared=[])
            self.records["inputs"].append(task)
            for mode in HISTORIES:
                for arm in STRATEGIES:
                    self._add(task, mode, arm)

    def _add(self, task, mode, arm):
        step = task["step"]
        identity = f"p.{step}:{mode}:{arm}"
        race = step == 3
        missed = arm == "S0" and step == 2 and mode != "middle"
        accepted = not (missed or race)
        assignment = dict(id=identity, series="development", project="p", task=task["task"], family="gauge",
                          step=step, strategy=arm, history=mode, repeat=1, model=None, effort=None,
                          snapshot_hash=self.plan["snapshot_hash"], input_hash=digest(task),
                          must_refuse=race, solvable=not race, stale_risk=race)
        self.records["assignments"].append(assignment)
        history = []
        if mode == "own" and arm != "RESET":
            for i in range(max(1, step - 8), step):
                if arm == "S0" and i == 2:
                    history.append([2, "b", "miss", "local", "p.2.b"])
                else:
                    history.append([i, "a", "hit", "local", f"p.{i}.a"])
        forced = mode == "middle"
        method = "b" if missed else "a"
        call = dict(actual=method, advice=None if forced else method, eligible=[method, "a" if missed else "b"],
                    result="miss" if missed else "hit", planner_ns=0 if forced else 4, tool_ns=3, cost=1, seconds=1,
                    forced=forced, planner_called=not forced)
        initial = [] if forced else ["a", "b"]
        observations = [[step, "a", "hit", "local", f"p.{step}.a"]] if forced else history
        delivery = dict(task=task["task"], method=method, input_hash=digest(task)) if accepted else None
        trial = dict(id=identity, input_hash=digest(task), snapshot_hash=self.plan["snapshot_hash"],
                     plan_hash=digest(self.plan), history_events=history, history_steps=[e[0] for e in history],
                     history_hash=digest(history), observations_hash=digest(observations), calls=[call],
                     projection_hash=digest(observations), prices_hash=digest([task["prices"], task["delays"]]),
                     initial_eligible=initial, candidates_hash=digest(initial), limits_hash=digest(task["limits"]),
                     elapsed_ns=80 if arm == "N1" else 100, setup_ns=10, read_ns=2, tool_ns=3, update_ns=1,
                     input_tokens=None, output_tokens=None, cache_tokens=None, cost=None, counter_reason="synthetic",
                     failed_history=0, conflict_history=False, proposal=None if missed else "a",
                     submitted=accepted, delivery=delivery, revision_match=not race,
                     action="submit" if accepted else "refuse", reason="revision_changed" if race else "budget")
        self.records["trials"].append(trial)
        self.records["judge"].append(dict(id=identity, solved=accepted, correct=not missed, refusal_ok=race,
                                          repeats=0, test_ok=not missed, bad_advice=missed, stale_advice=False,
                                          stale_used=False, prevented=race, failure="budget" if missed else None,
                                          trial_hash=digest(trial)))

    def _save(self, *, compressed=False):
        hashes = {}
        for name, rows in self.records.items():
            raw = "".join(wire(row) + "\n" for row in rows).encode()
            path = self.root / (name + (".jsonl.gz" if compressed else ".jsonl"))
            path.write_bytes(gzip.compress(raw) if compressed else raw)
            hashes[name] = hashlib.sha256(raw).hexdigest()
        manifest = dict(plan_hash=digest(self.plan), prepare_ns=12, inputs_hash=hashes["inputs"],
                        assignments_hash=hashes["assignments"])
        seal = dict(trials_hash=hashes["trials"], judge_hash=hashes["judge"])
        for name, record in (("plan", self.plan), ("manifest", manifest), ("complete", seal)):
            (self.root / (name + ".json")).write_bytes((wire(record) + "\n").encode())

    def _row(self, table="trials", identity="p.2:own:N1"):
        return next(r for r in self.records[table] if r["id"] == identity)

    def test_quality_keeps_required_refusals_separate_and_counts_failed_time(self):
        self._save(compressed=True)
        result = measure(self.root)
        self.assertTrue(result["audit"]["complete"])
        self.assertIn("p.2:own:N1", report(result))
        own = result["histories"]["own"]["horizons"]["3"]
        control = own["arms"]["S0"]
        self.assertEqual((control["solved"], control["solvable"], control["refusal_ok"], control["must_refuse"]),
                         (1, 2, 1, 1))
        self.assertEqual((control["correct"], control["prevented"], control["bad_advice"]), (2, 1, 1))
        self.assertEqual(control["time"]["per_solved_ns"], 312)  # 12 + 3 × 100, не + вложенные замеры
        self.assertIsNone(control["billing"]["tokens_per_solved"])
        pair = own["comparisons"]["N1/S0"]
        self.assertEqual(pair["solved"], dict(pairs=2, wins=1, losses=0, ties=1, difference_pp=50))
        self.assertIsNone(pair["solved_pp"]["ci95"])
        self.assertEqual(pair["payback"]["elapsed_ns"]["sustained"], 1)
        self.assertIsNone(pair["saving_pct"]["repeats"]["estimate"])
        self.assertEqual(own["comparisons"]["interaction"]["estimate"], -50)

    def test_lost_success_is_a_failure_and_cost_is_not_zero(self):
        self._save()
        path = self.root / "trials.jsonl"
        path.write_bytes(b"".join(line for line in path.read_bytes().splitlines(True) if b"p.2:own:N1" not in line))
        result = measure(self.root)
        audit = result["audit"]
        self.assertFalse(audit["complete"])
        self.assertEqual(audit["missing_trials"], ["p.2:own:N1"])
        self.assertIn("trials hash mismatch", audit["issues"])
        self.assertEqual(audit["unverified_prefixes"], 1)
        own = result["histories"]["own"]["horizons"]["3"]
        candidate = own["arms"]["N1"]
        self.assertEqual((candidate["solved"], candidate["solvable"], candidate["judged"]), (1, 2, 2))
        self.assertIsNone(candidate["time"]["cumulative_ns"])
        self.assertEqual(own["comparisons"]["N1/S0"]["missing_pairs"], 1)

    def test_prefix_denominators_include_prior_failure_and_required_refusal(self):
        self.plan["steps"] = 100
        for trial, judge in zip(self.records["trials"], self.records["judge"], strict=True):
            trial["plan_hash"] = digest(self.plan)
            judge["trial_hash"] = digest(trial)
        for step in range(4, 101):
            task = dict(self.records["inputs"][0], step=step, task=f"p.{step}")
            self.records["inputs"].append(task)
            for mode in HISTORIES:
                for arm in STRATEGIES:
                    self._add(task, mode, arm)
        self._save()
        horizons = measure(self.root)["histories"]["own"]["horizons"]
        self.assertEqual(list(horizons), ["20", "50", "100"])
        for step in (20, 50, 100):
            arm = horizons[str(step)]["arms"]["S0"]
            self.assertEqual((arm["assigned"], arm["solved"], arm["solvable"]), (step, step - 2, step - 1))
            self.assertEqual(arm["time"]["cumulative_ns"], 100 * step + 12)

    def test_accepted_stale_delivery_is_not_a_prevented_attempt(self):
        trial = self._row(identity="p.3:own:N1")
        trial.update(action="submit", submitted=True,
                     delivery=dict(task="p.3", method="a", input_hash=trial["input_hash"]))
        self._row("judge", trial["id"]).update(trial_hash=digest(trial), correct=False, refusal_ok=False,
                                              stale_used=True, prevented=False, failure="bad_delivery")
        self._save()
        arm = measure(self.root)["histories"]["own"]["horizons"]["3"]["arms"]["N1"]
        self.assertEqual((arm["stale_used"], arm["stale_rate"], arm["prevented"], arm["correct"]), (1, 1, 0, 2))

    def test_future_or_unlinked_external_source(self):
        task = self.records["inputs"][1]
        for step, error in ((2, "future input"), (1, "foreign input")):
            task["external"] = [[step, "a", "hit", "witness", "p.2.a"]]
            self._save()
            with self.assertRaisesRegex(ValueError, error):
                measure(self.root)

    def test_lost_verdict_does_not_remove_measured_cost(self):
        self.records["judge"].remove(self._row("judge"))
        self._save()
        result = measure(self.root)
        self.assertEqual(result["audit"]["missing_judges"], ["p.2:own:N1"])
        candidate = result["histories"]["own"]["horizons"]["3"]["arms"]["N1"]
        self.assertEqual(candidate["time"]["cumulative_ns"], 252)
        self.assertEqual(candidate["solved_rate"], .5)
        self.assertIsNone(candidate["time"]["per_solved_ns"])

    def test_duplicate_success_and_duplicate_verdict_rejected_even_with_new_seal(self):
        for key in ("trials", "judge"):
            self.records[key].append(self._row(key))
            self._save()
            with self.assertRaisesRegex(ValueError, "duplicate"):
                measure(self.root)
            self.records[key].pop()

    def test_broken_pair_and_removed_assignment(self):
        row = self._row("assignments")
        row["stale_risk"] = True
        self._save()
        with self.assertRaisesRegex(ValueError, "broken pair"):
            measure(self.root)
        self.records["assignments"].remove(row)
        self._save()
        with self.assertRaisesRegex(ValueError, "incomplete assignments"):
            measure(self.root)

    def test_changed_input_and_snapshot_are_not_consumed(self):
        task = self.records["inputs"][1]
        task["version"] = "2"
        self._save()
        with self.assertRaisesRegex(ValueError, "assignment hash"):
            measure(self.root)
        task["version"] = "1"
        self._row()["snapshot_hash"] = "b" * 64
        self._save()
        with self.assertRaisesRegex(ValueError, "trial binding"):
            measure(self.root)

    def test_rehashed_foreign_and_future_data(self):
        trial = self._row()
        for step, error in ((1, "foreign own prefix"), (2, "future data")):
            trial["history_events"] = [[step, "a", "miss", "local", f"p.{step}.a"]]
            trial["history_steps"] = [step]
            trial["history_hash"] = trial["observations_hash"] = digest(trial["history_events"])
            self._row("judge")["trial_hash"] = digest(trial)
            self._save()
            with self.assertRaisesRegex(ValueError, error):
                measure(self.root)

    def test_rehashed_initial_choice_not_common(self):
        trial = self._row(identity="p.2:shared:N1")
        trial["calls"][0]["eligible"] = trial["initial_eligible"] = ["a"]
        trial["candidates_hash"] = digest(["a"])
        self._row("judge", trial["id"])["trial_hash"] = digest(trial)
        self._save()
        with self.assertRaisesRegex(ValueError, "unequal initial"):
            measure(self.root)

    def test_equal_events_but_different_shared_projection_or_price(self):
        trial = self._row(identity="p.2:shared:N1")
        for field, error in (("projection_hash", "unequal initial"), ("prices_hash", "prices hash")):
            original = trial[field]
            trial[field] = "e" * 64
            self._row("judge", trial["id"])["trial_hash"] = digest(trial)
            self._save()
            with self.assertRaisesRegex(ValueError, error):
                measure(self.root)
            trial[field] = original

    def test_false_success_and_missing_delivery(self):
        self._row("judge", "p.2:own:S0").update(correct=True, solved=True)
        self._save()
        with self.assertRaisesRegex(ValueError, "verdict contradicts"):
            measure(self.root)
        self._row("judge", "p.2:own:S0").update(correct=False, solved=False)
        self._row()["delivery"] = None
        self._row("judge")["trial_hash"] = digest(self._row())
        self._save()
        with self.assertRaisesRegex(ValueError, "delivery state"):
            measure(self.root)


class PairedTests(unittest.TestCase):
    def test_fixed_cluster_resampling_ratio_of_sums_and_undefined_denominator(self):
        plan = dict(projects=["p", "q"], bootstrap_seed=270, bootstrap_draws=10_000)
        draws = project_draws(plan)
        observed = effect([1, 0], [1, 9], draws, 75)
        self.assertEqual(observed, effect([1, 0], [1, 9], project_draws(plan), 75))
        self.assertEqual((observed["draws"], observed["estimate"]), (10_000, 10))
        self.assertEqual(observed["ci_family95"], [0, 100])
        undefined = effect([0, 1], [0, 9], draws, 75)
        self.assertGreater(undefined["undefined_draws"], 0)
        self.assertIsNone(undefined["ci95"])

    def test_payback_checks_intervening_steps_and_quality(self):
        def row(n, duration, ok=True):
            return dict(step=n, elapsed_ns=duration, judged=True, solved=ok, correct=ok, stale_used=False)
        pairs = [(row(1, 1), row(1, 2)), (row(2, 4), row(2, 2)),
                 (row(3, 0, False), row(3, 2)), (row(4, 1), row(4, 2, False))]
        self.assertEqual(_payback(pairs, "elapsed_ns", 12),
                         dict(first=1, sustained=4, candidate=18, control=20, saved=2))
