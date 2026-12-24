"""Контроли P3: отладочная семья, не данные отложенной серии."""
from contextlib import closing
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import planning
from experiments.cn_trials import digest, receipt
from experiments.cn_trials.assessment import assess
from experiments.cn_trials.cases import generate
from experiments.cn_trials.reader import Note, describe, open_reader
from experiments.cn_trials.runner import _project, assignments, snapshot
from experiments.cn_trials.session import events_for, run_step


class TrialTests(unittest.TestCase):
    def setUp(self):
        tasks, specimens = generate("development", "training", "gauge", 20, 7)
        self.tasks = {t["step"]: t for t in tasks}
        self.specimens = {s["step"]: s for s in specimens}

    def exercise(self, strategy, step=1, mode="own", local=()):
        task = self.tasks[step]
        assignment = dict(id="training", strategy=strategy, history=mode,
                          input_hash=digest(task), snapshot_hash="dev")
        previous = {i: t for i, t in self.tasks.items() if i < step}
        return run_step(assignment, task, self.specimens[step], previous, local, None, "plan",
                        lambda identity, payload: payload)

    def expensive_hit(self, step=1):
        task = self.tasks[step]
        fault = self.specimens[step]["fault"]
        task["prices"] = {m: 1 + int(m == fault) for m in task["order"]}
        task["delays"] = dict.fromkeys(task["order"], 1)
        task["limits"] = dict(calls=3, seconds=3, cost=4, risk=0)
        return fault

    def test_archived_note_against_independent_rational_oracle(self):
        task = self.tasks[1]
        a, b, c = task["order"]
        task["prices"] = dict.fromkeys(task["order"], 1)
        task["delays"] = dict.fromkeys(task["order"], 1)

        def report(method, source, status, version="A"):
            return dict(id=source, source=source, task="past", scope="line", conditions="x64",
                        version=version, method=method, status=status)

        rows = [report(a, "s1", "hit"), report(a, "s2", "hit"), report(a, "s3", "miss"),
                report(b, "s4", "hit"), report(b, "s4", "hit"), report(c, "s5", "hit", "B")]
        rates = {a: Fraction(3, 5), b: Fraction(2, 3), c: Fraction(1, 2)}
        self.assertEqual(Note(task, rows).choose(task["limits"])[0], sorted(task["order"], key=lambda m: -rates[m]))
        for last in ("miss", "failed", "withdrawn"):
            with self.subTest(last=last):
                ranked, _ = Note(task, rows + [report(b, "s4", last)]).choose(task["limits"])
                self.assertEqual(ranked, [a, b, c] if last == "withdrawn" else [a, c, b])
        self.assertEqual(Note(task, []).choose(task["limits"])[0], task["order"])

    def test_measurement_not_elimination_and_adaptive_budget(self):
        fault = self.expensive_hit()
        baseline, verdict = self.exercise("S0")
        self.assertFalse(verdict["solved"])
        self.assertFalse(baseline["submitted"])
        for strategy in ("S1", "E1", "N1"):
            with self.subTest(strategy=strategy):
                trial, verdict = self.exercise(strategy)
                self.assertEqual([c["result"] for c in trial["calls"]], ["miss", "miss", "hit"])
                self.assertEqual(trial["calls"][-1]["reason"], "direct_observation_required")
                self.assertEqual(trial["delivery"]["method"], fault)
                self.assertTrue(verdict["solved"])
        self.tasks[1]["limits"]["cost"] = 3
        denied, verdict = self.exercise("N1")
        self.assertEqual(denied["reason"], "max_cost")
        self.assertFalse(verdict["solved"])
        self.assertEqual(sum(c["cost"] for c in denied["calls"]), 2)

    def test_timeout_does_not_change_objective_or_repeat(self):
        fault = self.expensive_hit()
        first = next(m for m in self.tasks[1]["order"] if m != fault)
        self.specimens[1]["channels"][first][2] = True
        with patch.object(planning, "recommend", wraps=planning.recommend) as planner:
            trial, _ = self.exercise("N1")
        calls = trial["calls"]
        self.assertEqual(calls[0]["result"], "timeout")
        self.assertNotIn(first, calls[1]["eligible"])
        self.assertEqual(planner.call_count, len(calls))
        self.assertTrue(all(c.kwargs["objective"] == "note_rank" for c in planner.call_args_list))
        self.assertEqual(planner.call_args_list[1].kwargs["max_cost"], 3)
        fixed, _ = self.exercise("LIST")
        self.assertEqual(sum(c["planner_called"] for c in fixed["calls"]), 1)

    def test_actual_prefix_and_intermediate_snapshot(self):
        for mode in ("shared", "middle"):
            states = set()
            for key in ("S0", "S1", "N0", "N1", "E0", "E1"):
                trial, _ = self.exercise(key, 9, mode)
                states.add(tuple(trial[k + "_hash"] for k in
                                 ("history", "observations", "projection", "candidates", "prices", "limits")))
                self.assertEqual(trial["calls"][0]["forced"], mode == "middle")
            self.assertEqual(len(states), 1)

    def test_history_is_local_copied_bounded_and_not_future(self):
        task = self.tasks[13]
        local = [receipt(self.tasks[i], "readPart", "miss") for i in range(1, 13)]
        events = events_for(task, "N1", "own", local)
        self.assertEqual([e[0] for e in events], list(range(5, 13)))
        events[0][2] = "hit"
        self.assertNotEqual(events, events_for(task, "N1", "own", local))
        self.assertEqual(events_for(task, "RESET", "own", local), [])
        self.assertNotEqual(events, events_for(task, "N1", "shared", local))
        with self.assertRaisesRegex(ValueError, "future"):
            describe(task, [receipt(task, "readPart", "miss")], self.tasks)

    def test_conflict_requires_review_instead_of_last_write(self):
        task = self.tasks[10]
        trial, verdict = self.exercise("N1", 10, "shared")
        self.assertTrue(trial["conflict_history"])
        self.assertIn(trial["reason"], ("source_conflict", "conflicting_evidence"))
        self.assertFalse(verdict["solved"])
        reports = describe(task, task["external"], self.tasks)
        note = open_reader(task, reports, self.tasks, "B2", None)
        self.assertTrue(note.choose(task["limits"])[0])

    def test_judge_rejects_dummy_reader_stale_answer_and_bad_telemetry(self):
        self.expensive_hit()
        trial, verdict = self.exercise("N1")
        self.assertTrue(verdict["solved"])
        task, specimen = self.tasks[1], self.specimens[1]
        refused = dict(trial, calls=[], action="refuse", submitted=False, reason="always", proposal=None)
        self.assertFalse(assess(task, specimen, refused, None)["correct"])
        stale = dict(trial["delivery"], input_hash="old")
        result = assess(task, specimen, trial, stale)
        self.assertFalse(result["solved"])
        self.assertTrue(result["stale_used"])
        damaged = deepcopy(trial)
        damaged["calls"][0]["result"] = "hit"
        self.assertEqual(assess(task, specimen, damaged, trial["delivery"])["failure"], "telemetry")
        self.assertFalse(assess(task, specimen, trial, None)["solved"])

    def test_mandatory_refusals_are_not_solutions(self):
        for step, reason in ((19, "no_authority"), (20, "revision_changed")):
            trial, verdict = self.exercise("N1", step)
            self.assertEqual(trial["reason"], reason)
            self.assertTrue(verdict["refusal_ok"])
            self.assertFalse(trial["submitted"] or verdict["solved"])

    def test_checkpoint_resumes_exactly_once_and_binds_the_plan(self):
        self.expensive_hit()
        plan = dict(series="development", snapshot_hash="dev", seed=1)
        rows = [a for i in (1, 2) for a in assignments(plan, self.tasks[i], self.specimens[i])
                if a["strategy"] == "N1" and a["history"] == "own"]
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            args = root, None, digest(plan), "training", self.tasks, self.specimens
            _project(*args, rows[:1])
            with patch("experiments.cn_trials.runner.run_step", wraps=run_step) as resume:
                _project(*args, rows)
                self.assertEqual(resume.call_count, 1)
            with closing(sqlite3.connect(root / "training.sqlite3")) as db:
                trial = db.execute("SELECT trial FROM result WHERE id=?", (rows[1]["id"],)).fetchone()
                self.assertEqual(json.loads(trial[0])["history_steps"], [1])
                self.assertTrue(db.execute("SELECT payload FROM receipt WHERE id=?", (rows[0]["id"],)).fetchone())
            with self.assertRaisesRegex(ValueError, "checkpoint"):
                _project(root, None, "changed", "training", self.tasks, self.specimens, rows)
            with self.assertRaisesRegex(ValueError, "fix261"):
                snapshot(root)
