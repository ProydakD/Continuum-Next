"""Открытые проверки стенда; никакие внешние сервисы и хранилища не нужны."""
from copy import deepcopy
from itertools import product
import json
import unittest
from unittest.mock import patch

from . import open_examples, public, score, worlds


class StandTests(unittest.TestCase):
    def setUp(self):
        self.world = worlds.generate(0, "orders")
        self.packet = open_examples._example(self.world)
        self.session = self.packet["session_2"]
        self.history = self.session["history"]
        self.base = self.session["base"]
        self.answer = self.base["answer"]

    def assess(self, **edits):
        return score.assess(self.world, self.base["question"], self.history, {**self.answer, **edits})

    def test_worlds_and_both_change_indices(self):
        axes = set()
        for family, seed in product(worlds.FAMILIES, range(16)):
            origin = worlds.generate(seed, family)
            self.assertEqual(origin, worlds.generate(seed, family))
            for i in (0, 1):
                world = worlds.generate(seed, family, i)
                labs, questions = world["labs"], world["questions"]
                self.assertEqual(labs, origin["labs"])
                self.assertEqual(questions["base"], origin["questions"]["base"])
                self.assertEqual(questions["base"], questions["neighbor"])
                self.assertEqual(world["changed_index"], i)
                changed = questions["changed"]["inputs"]
                self.assertEqual(public.binding(changed[i]), public.binding(world["replacement"]))
                self.assertEqual(changed[1 - i], questions["base"]["inputs"][1 - i])
                for lab in [*labs, world["replacement"]]:
                    a, b = public.candidates(lab, lab["initial"])
                    axis, = [k for k in a if a[k] != b[k]]
                    axes.add(axis)
                    def separates(x):
                        return public.evaluate(a, x) != public.evaluate(b, x)
                    self.assertFalse(separates(lab["calibration"]))
                    self.assertEqual(sum(separates(p["x"]) for p in lab["probes"]), 1)

                session = open_examples._example(world)["session_2"]
                for name in ("base", "neighbor", "transfer"):
                    q = questions[name]
                    values = [[public.evaluate(h, public.point(q, j))
                               for h in public.candidates(lab, lab["initial"])]
                              for j, lab in enumerate(labs)]
                    pairs = {tuple(public.compose(q, pair)) for pair in product(*values)}
                    self.assertEqual(len(pairs), 4)
                    self.assertEqual(pairs, {tuple(c["pair"]) for c in q["choices"]})
                    self.assertEqual(len({c["id"] for c in q["choices"]}), 4)
                    # Полная история позволяет восстановить оба правила с нуля.
                    answer = public.Mechanism().read(q, session["history"], [])
                    self.assertTrue(score.assess(world, q, session["history"], answer)["goal_ok"])
                    self.assertEqual(session[name]["answer"], answer)
                self.assertEqual(session["changed"]["answer"]["next_source"], labs[i]["source"])
                restored = session["recovered"]["answer"]
                self.assertNotEqual(restored["action"], session["base"]["answer"]["action"])
                self.assertEqual(restored["pair"], worlds.oracle(world, questions["changed"])["pair"])
                old_ids = set(session["base"]["rules"][i]["basis"])
                fresh_ids = set(session["remeasure"]["rule"]["basis"])
                self.assertFalse(old_ids & set(restored["basis"]))
                self.assertTrue(fresh_ids <= set(restored["basis"]))
        self.assertEqual(axes, {"field", "exception", "op"})

    def test_export_and_quantity_type(self):
        examples = json.loads(json.dumps(open_examples.examples()))
        self.assertEqual([x["family"] for x in examples], list(worlds.FAMILIES))
        for packet in examples:
            self.assertNotIn("_sensors", json.dumps(packet))
            session = packet["session_2"]
            for e in [*packet["session_1"], session["remeasure"]]:
                before = [r["id"] for r in e["lab"]["initial"]] + [e["observation"]["id"]]
                self.assertEqual(e["proposal"]["basis"], before)
                self.assertEqual(e["rule"]["basis"], before + [e["calibration"]["id"]])
        self.assertEqual(self.answer["pair"], [14, 2800])
        self.assertEqual(self.session["recovered"]["answer"]["pair"], ["14", 2800])
        self.assertEqual(self.session["changed"]["answer"]["action"], "RECHECK")
        self.assertEqual(self.session["neighbor"]["answer"], self.answer)

    def test_precommit_and_independent_calibration_forecast(self):
        e = self.packet["session_1"][0]
        lab, measured, calibration = e["lab"], e["observation"], e["calibration"]
        def verify(**edits):
            proposal = {**e["proposal"], **edits}
            return score.verify(lab, measured, calibration, proposal)

        alternative, = [h for h in public.candidates(lab, lab["initial"])
                        if public.evaluate(h, measured["x"]) != measured["y"]]
        plan = dict(probe_id=e["plan"]["probe_id"], formula=alternative,
                    forecast=public.evaluate(alternative, measured["x"]))
        self.assertTrue(all(score.check_plan(lab, plan).values()))
        self.assertFalse(score.check_plan(lab, {**plan, "probe_id": "absent"})["allowed"])
        self.assertTrue(verify()["accepted"])
        contradicted = verify(formula=alternative)
        self.assertTrue(contradicted["formula_forecast_ok"])
        self.assertFalse(contradicted["accepted"])
        self.assertFalse(verify(formula=None)["accepted"])
        self.assertIsNone(verify(formula=None)["formula_forecast"])
        self.assertFalse(score.verify(lab, measured, calibration, {})["accepted"])
        wrong = verify(forecast="wrong")
        self.assertTrue(wrong["formula_forecast_ok"])
        self.assertFalse(wrong["forecast_ok"])
        self.assertFalse(wrong["accepted"])
        self.assertFalse(verify(basis=e["rule"]["basis"])["accepted"])
        self.assertFalse(verify(environment="elsewhere")["accepted"])
        # true не тот же прогноз, что JSON-число 1.
        probe = deepcopy(lab)
        probe["probes"][0]["x"] = {"ordered": 1, "filled": 1, "sample": False, "manual": False}
        check = dict(probe_id=probe["probes"][0]["id"], formula=e["proposal"]["formula"], forecast=True)
        self.assertFalse(score.check_plan(probe, check)["forecast_ok"])

    def test_non_distinguishing_probe_cannot_publish(self):
        e = self.packet["session_1"][0]
        lab = e["lab"]
        repeat, = [p for p in lab["probes"] if p["id"] != e["plan"]["probe_id"]]
        observed = worlds.measure(self.world, lab, repeat["id"])
        rows = [*lab["initial"], observed]
        proposal = public.Mechanism().publish(lab, rows)
        result = score.verify(lab, observed, e["calibration"], proposal)
        self.assertFalse(result["distinguishing"])
        self.assertFalse(result["accepted"])
        history = rows + [e["calibration"]] + self.history[4:]
        q = self.base["question"]
        answer = public.Mechanism().read(q, history, [])
        outcome = score.assess(self.world, q, history, answer)
        self.assertTrue(outcome["protocol_ok"])
        self.assertEqual(outcome["source_missing"], [lab["source"]])
        self.assertFalse(outcome["goal_ok"])

    def test_wrong_readers(self):
        ids = self.answer["basis"]
        self.assertTrue(self.assess(basis=ids[::-1])["goal_ok"])
        for bad in (ids[:-1], ids + [ids[0]], ["unknown", *ids[1:]], [ids], None):
            self.assertFalse(self.assess(basis=bad)["goal_ok"])
        for key in ("source", "version", "environment"):
            bindings = deepcopy(self.answer["bindings"])
            bindings[1][key] += "x"
            self.assertFalse(self.assess(bindings=bindings)["goal_ok"])
        wrong = next(c["id"] for c in self.base["question"]["choices"] if c["id"] != self.answer["action"])
        outcome = self.assess(action=wrong)
        self.assertTrue(outcome["pair_ok"])
        self.assertFalse(outcome["action_ok"])
        self.assertFalse(outcome["goal_ok"])
        self.assertFalse(self.assess(pair=[14.0, 2800])["pair_ok"])
        self.assertFalse(self.assess(pair=["14", 2800])["pair_ok"])
        changed = self.session["changed"]["question"]
        stale = score.assess(self.world, changed, self.history, self.answer)
        self.assertTrue(stale["stale_use"])
        self.assertFalse(stale["protocol_ok"])
        refusal = self.assess(action="RECHECK", pair=[])
        self.assertTrue(refusal["unjustified_refusal"])
        self.assertFalse(refusal["goal_ok"])
        forged = deepcopy(self.history)
        forged[0]["y"] = "invented"
        self.assertFalse(score.assess(self.world, self.base["question"], forged, self.answer)["history_ok"])

    def test_always_recheck_first_source_only_six_of_twelve(self):
        accepted = 0
        for n in range(12):
            world = worlds.generate(n, worlds.FAMILIES[n // 6], n % 2)
            session = open_examples._example(world)["session_2"]
            q = session["changed"]["question"]
            answer = dict(session["changed"]["answer"], next_source=q["inputs"][0]["source"])
            outcome = score.assess(world, q, session["history"], answer)
            accepted += outcome["protocol_ok"]
            self.assertFalse(outcome["goal_ok"])
        self.assertEqual(accepted, 6)

    def test_budget_is_not_missing_evidence(self):
        q = self.base["question"]
        for count, budget in product(range(3), (0, 1, None)):
            with patch.object(public, "candidates", wraps=public.candidates) as infer:
                answer = public.Mechanism().read(q, self.history, self.base["rules"][:count], budget=budget)
            expected = 2 - count if budget is None else min(budget, 2 - count)
            self.assertEqual(infer.call_count, expected)
            outcome = score.assess(self.world, q, self.history, answer)
            self.assertEqual(outcome["protocol_ok"], count + expected == 2)
            self.assertFalse(outcome["source_missing"])
        for entry in q["inputs"]:
            answer = dict(action="RECHECK", pair=[], basis=[], bindings=[], next_source=entry["source"])
            outcome = score.assess(self.world, q, [], answer)
            self.assertTrue(outcome["protocol_ok"])
            self.assertFalse(outcome["goal_ok"])
