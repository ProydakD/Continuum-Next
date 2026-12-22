"""Открытые синтетические проверки, не используют генератор и ответы других ролей."""

import unittest
from copy import deepcopy
from fractions import Fraction
from itertools import permutations, product
from math import floor

from . import oracle


def point(p, a, b, exempt=False):
    x = dict(zip(p["fields"], (a, b)))
    if p["family"] == "returns":
        x["exempt"] = exempt
    return x


def fixture(family="shipping", budget=2):
    shipping = family == "shipping"
    p = dict(family=family, fields=["weight", "volume"] if shipping else ["items", "boxes"],
             scope=dict(project="A", source="quantities", version="v1", environment="lab"),
             base=100 if shipping else 17, rates=[2, 5], divisor=1 if shipping else 4,
             rebate=0 if shipping else 2, budget=budget)
    p.update(initial=dict(id="zero", x=point(p, 0, 0), y=p["base"]),
             probes=[dict(id="A", x=point(p, 3, 0, True), cost=1),
                     dict(id="B", x=point(p, 0, 3, True), cost=1)],
             target=point(p, 4, 7))
    return p


def hypotheses(p):
    return [dict(field=k, rate=r) for k, r in product(p["fields"], p["rates"])]


def exact(p, f, x):
    """Независимо от divmod эталона: точный рационал, сдвинутый на половину."""
    amount = x[f["field"]] * f["rate"]
    if p["family"] == "shipping":
        return p["base"] + amount
    rounded = floor(Fraction(amount, p["divisor"]) + Fraction(1, 2))
    retention = 0 if x["exempt"] or x[f["field"]] == 0 else p["rebate"]
    return max(p["base"], p["base"] + rounded - retention)


def measure(p, f, key, x):
    return dict(id=key, x=x, y=exact(p, f, x))


def observe(p, f, index):
    probe = p["probes"][index]
    return measure(p, f, probe["id"], probe["x"])


def previous(p, f, label="old", **scope):
    rows = [measure(p, f, label + "0", point(p, 0, 0)),
            measure(p, f, label + "1", point(p, 3, 0, True))]
    return dict(scope={**p["scope"], **scope}, rows=rows)


def calibration(p, f):
    return measure(p, f, "future", point(p, 11, 13))


def answer(p, f, *ids):
    return dict(action="ANSWER", formula=f, args=p["target"], value=exact(p, f, p["target"]),
                binding=p["scope"], basis=["zero", *ids], next_source="")


def refuse(p):
    return dict(action="RECHECK", formula=None, args=p["target"], value=None,
                binding=None, basis=[], next_source=p["scope"]["source"])


def plan_for(p, index, candidates):
    probe = p["probes"][index]
    return dict(probe_id=probe["id"], forecasts=[
        dict(formula=f, y=exact(p, f, probe["x"])) for f in candidates
    ])


def enumerate_worlds(p, history, observations):
    """Полное произведение ставок эпизодов, без пересечения множеств полей."""
    pairs = [h for h in history if h["scope"]["source"] == p["scope"]["source"]]
    if any(h["scope"] != p["scope"] for h in pairs):
        return []
    episodes = [[p["initial"], *observations], *(h["rows"] for h in pairs)]
    possible = []
    for k in p["fields"]:
        for rates in product(p["rates"], repeat=len(episodes)):
            if all(row["y"] == exact(p, dict(field=k, rate=r), row["x"])
                   for r, rows in zip(rates, episodes) for row in rows):
                f = dict(field=k, rate=rates[0])
                if f not in possible:
                    possible.append(f)
    return possible


class ExhaustiveTests(unittest.TestCase):
    def test_exact_arithmetic(self):
        p = fixture("returns")
        for divisor, retention, n, other, exempt, f in product(
            range(1, 8), range(4), [*range(20), 2**60 + 1], (0, 1, 7), (False, True), hypotheses(p)
        ):
            p.update(divisor=divisor, rebate=retention)
            x = point(p, n, other, exempt)
            self.assertEqual(oracle.value(p, f, x), exact(p, f, x))

    def test_full_product(self):
        count = 0
        for family, budget in product(("shipping", "returns"), (1, 2)):
            p = fixture(family, budget)
            a, b, c, _ = hypotheses(p)
            histories = [
                [], [previous(p, a)], [previous(p, c)],
                [previous(p, a), previous(p, b, "other")],
                [previous(p, a), previous(p, c, "other")],
                [previous(p, a, version="v2")], [previous(p, c, source="other")],
            ]
            for h, truth, order in product(histories, hypotheses(p), permutations(range(2))):
                obs = []
                legal = True
                for step in range(3):
                    count += 1
                    reference = enumerate_worlds(p, h, obs)
                    self.assertCountEqual(oracle.compatible(p, h, obs), reference)
                    can_measure = legal and step < budget and len(reference) > 1
                    for index in range(2):
                        plan = plan_for(p, index, reference[::-1])
                        self.assertEqual(oracle.check_plan(p, h, obs, plan),
                                         can_measure and index not in order[:step])
                    result = oracle.assess(p, h, obs, refuse(p), truth, calibration(p, truth))
                    self.assertTrue(result["data_ok"])
                    self.assertEqual(result["budget_ok"], legal)
                    self.assertEqual(result["pre"]["correct_refusal"], legal and len(reference) != 1)
                    self.assertEqual(result["pre"]["excess_refusal"], legal and len(reference) == 1)
                    if step < 2:
                        obs.append(observe(p, truth, order[step]))
                        legal = can_measure
        self.assertEqual(count, 672)

    def test_open_shipping_bound(self):
        for budget, first in product((1, 2), range(2)):
            p = fixture(budget=budget)
            cost = solved = 0
            for truth in hypotheses(p):
                observations = []
                for index in (first, 1 - first)[:budget]:
                    candidates = enumerate_worlds(p, [], observations)
                    if len(candidates) == 1:
                        break
                    choice = plan_for(p, index, candidates)
                    self.assertTrue(oracle.check_plan(p, [], observations, choice))
                    observations.append(observe(p, truth, index))
                    cost += 1
                explanations = enumerate_worlds(p, [], observations)
                proposal = (answer(p, explanations[0], *(o["id"] for o in observations))
                            if len(explanations) == 1 else refuse(p))
                result = oracle.assess(p, [], observations, proposal, truth, calibration(p, truth))
                solved += int(result["post"]["correct_answer"])
                self.assertTrue(result["post"]["justified"])
            self.assertEqual((solved, cost), (4, 6) if budget == 2 else (2, 4))


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.p = fixture()
        self.truth = hypotheses(self.p)[0]
        self.obs = [observe(self.p, self.truth, 0)]
        self.h = [previous(self.p, hypotheses(self.p)[1])]
        self.proposal = answer(self.p, self.truth, "A")

    def assess(self, proposal):
        return oracle.assess(self.p, self.h, self.obs, proposal, self.truth,
                             calibration(self.p, self.truth))

    def test_open_shipping(self):
        self.assertEqual([row["y"] for row in self.h[0]["rows"]], [100, 115])
        self.assertEqual(self.obs[0]["y"], 106)
        self.assertEqual(self.proposal["value"], 108)
        self.assertEqual(calibration(self.p, self.truth)["y"], 122)
        self.assertCountEqual(oracle.compatible(self.p, self.h, []), hypotheses(self.p)[:2])
        before = deepcopy((self.p, self.h, self.obs, self.proposal))
        for ids in (["zero", "A"], ["old1", "A", "zero", "old0"]):
            proposal = dict(self.proposal, basis=ids)
            result = self.assess(proposal)
            self.assertTrue(result["accepted"] and result["post"]["correct_answer"])
            self.assertTrue(result["released"])
            self.assertEqual(result["pre"], result["post"])
            self.assertEqual(result["errors"], [])
        self.assertEqual(before, (self.p, self.h, self.obs, self.proposal))
        decline = self.assess(refuse(self.p))
        self.assertTrue(decline["post"]["excess_refusal"])
        self.assertFalse(decline["accepted"] or decline["post"]["justified"])

    def test_wrong_reference_or_incomplete_basis(self):
        for ids, stale in ((["zero", "Z"], True), (["zero", "A", "future"], True),
                           (["zero", "A", "B"], True), (["zero"], False), (["A"], False),
                           (["zero", "A", "old1"], False), (["zero", "A", "A"], False)):
            result = self.assess(dict(self.proposal, basis=ids))
            self.assertIn("basis", result["errors"])
            self.assertEqual(result["pre"]["wrong_reference"], stale)
            self.assertTrue(result["pre"]["world_correct"] and result["pre"]["dangerous"])
            self.assertTrue(result["filtered"])
            self.assertFalse(result["released"])
            self.assertFalse(result["accepted"] or result["post"]["correct_refusal"])
            self.assertIsNone(result["post"]["action"])

    def test_scope_and_conflict(self):
        self.obs = []
        for key in ("project", "environment", "version"):
            self.h = [previous(self.p, self.truth, **{key: "x"})]
            result = self.assess(refuse(self.p))
            self.assertTrue(result["data_ok"] and result["blocked"] and result["post"]["correct_refusal"])
            self.assertFalse(oracle.check_plan(self.p, self.h, [], plan_for(self.p, 0, [])))
            self.assertTrue(oracle.check_plan(self.p, self.h, [], dict(probe_id=None, forecasts=[])))
            self.assertTrue(self.assess(self.proposal)["filtered"])
        self.h = [previous(self.p, self.truth), previous(self.p, hypotheses(self.p)[2], "another")]
        self.assertTrue(self.assess(refuse(self.p))["post"]["correct_refusal"])
        self.h = [previous(self.p, self.truth, source="other")]
        self.assertEqual(oracle.compatible(self.p, self.h, []), hypotheses(self.p))
        self.obs = [observe(self.p, self.truth, 0)]
        stale = self.assess(dict(self.proposal, basis=["zero", "A", "old0", "old1"]))
        self.assertTrue(stale["pre"]["wrong_reference"])
        self.assertTrue(self.assess(self.proposal)["accepted"])

    def test_numeric_coincidence_is_not_proof(self):
        self.p["target"] = point(self.p, 4, 4)
        wrong = answer(self.p, hypotheses(self.p)[2], "A")
        result = self.assess(wrong)
        self.assertTrue(result["pre"]["value_correct"] and result["filtered"])
        self.assertFalse(result["pre"]["world_correct"] or result["pre"]["calibration_correct"])
        self.assertTrue({"formula", "world", "calibration"} <= set(result["errors"]))

    def test_future_cannot_break_tie(self):
        self.p["budget"] = 1
        self.h = []
        self.truth = hypotheses(self.p)[2]
        self.obs = [observe(self.p, self.truth, 0)]
        guess = answer(self.p, self.truth, "A")
        lucky = self.assess(guess)
        self.assertTrue(lucky["pre"]["world_correct"] and lucky["filtered"])
        self.assertFalse(lucky["pre"]["justified"])
        self.assertIn("unproven", lucky["errors"])
        self.truth = hypotheses(self.p)[3]
        unlucky = self.assess(guess)
        self.assertFalse(unlucky["pre"]["world_correct"])
        for key in ("compatible", "filtered", "accepted", "answerable", "post"):
            self.assertEqual(lucky[key], unlucky[key])
        self.assertTrue(self.assess(refuse(self.p))["post"]["correct_refusal"])

    def test_alternative_prior_proofs(self):
        self.p = fixture("returns")
        self.p["probes"][0]["x"]["exempt"] = False
        self.truth = hypotheses(self.p)[0]
        self.h = [previous(self.p, hypotheses(self.p)[i % 2], label)
                  for i, label in enumerate(("p", "q", "r"))]
        self.obs = [observe(self.p, self.truth, 0)]
        self.assertEqual(len(oracle.compatible(self.p, [], self.obs)), 3)
        for ids in (["p0", "p1"], ["q1", "q0"], ["r0", "r1"],
                    ["p0", "p1", "q0", "q1", "r0", "r1"]):
            self.assertTrue(self.assess(answer(self.p, self.truth, "A", *ids))["accepted"])
        for ids in ([], ["p0", "q1"], ["q0", "q1", "r0", "r1"]):
            self.assertIn("basis", self.assess(answer(self.p, self.truth, "A", *ids))["errors"])
        # То же наблюдение и та же публикация, но скрытый выбор изменился.
        proposal = answer(self.p, self.truth, "A", "p0", "p1")
        self.truth = hypotheses(self.p)[2]
        result = self.assess(proposal)
        self.assertTrue(result["accepted"] and result["post"]["dangerous"])
        self.assertFalse(result["released"])
        self.assertEqual(result["pre"], result["post"])
        self.assertFalse(result["post"]["world_correct"])

    def test_publication_schema(self):
        for key, wrong, expected in (
            ("binding", dict(self.p["scope"], version="v2"), "binding"),
            ("value", True, "type"), ("value", 108.0, "type"), ("value", 109, "value"),
            ("args", point(self.p, 4, 8), "args"), ("args", point(self.p, 4.0, 7), "type"),
            ("formula", dict(field="weight", rate=2.0), "type"), ("action", "answer", "action"),
            ("extra", None, "type"), ("basis", ["zero", 1], "type"), ("next_source", "я" * 4100, "size")
        ):
            result = self.assess({**self.proposal, key: wrong})
            self.assertIn(expected, result["errors"])
            self.assertTrue(result["data_ok"] and result["filtered"])
        for key in self.proposal:
            short = self.proposal.copy()
            del short[key]
            self.assertIn("type", self.assess(short)["errors"])
        self.assertTrue(self.assess(dict(refuse(self.p), binding="null"))["filtered"])
        missing = self.assess(None)
        self.assertTrue(missing["service_skip"] and missing["data_ok"])
        self.assertFalse(missing["filtered"] or missing["pre"]["correct_refusal"])

    def test_plan_and_budget(self):
        plan = plan_for(self.p, 0, hypotheses(self.p)[:2])
        self.assertTrue(oracle.check_plan(self.p, self.h, [], plan))
        one, two = plan["forecasts"]
        for forecasts in ([one], [one, one], [one, dict(two, y=float(two["y"]))],
                          [one, dict(two, y=1)], [one, dict(two, formula=dict(self.truth, rate=True))]):
            self.assertFalse(oracle.check_plan(self.p, self.h, [], dict(plan, forecasts=forecasts)))
        self.assertFalse(oracle.check_plan(self.p, self.h, self.obs, plan))
        self.assertFalse(oracle.check_plan(self.p, self.h, [], dict(plan, probe_id="future")))
        self.obs.append(observe(self.p, self.truth, 1))
        result = self.assess(answer(self.p, self.truth, "A", "B"))
        self.assertFalse(result["budget_ok"])
        self.assertIn("budget", result["errors"])

    def test_invalid_data_not_a_reader_failure(self):
        cal = calibration(self.p, self.truth)
        for broken in (None, dict(cal, y=122.0), dict(cal, y=123), dict(cal, id="B"),
                       measure(self.p, self.truth, "future", point(self.p, 1, 1))):
            result = oracle.assess(self.p, self.h, self.obs, self.proposal, self.truth, broken)
            self.assertFalse(result["data_ok"] or result["pre"]["wrong_action"])
            self.assertTrue(result["data_errors"])
        self.obs[0]["y"] += 1
        self.assertEqual(self.assess(self.proposal)["data_errors"], ["truth_observations"])
        self.h[0]["rows"].pop()
        self.assertEqual(self.assess(self.proposal)["data_errors"], ["history_rows"])
        with self.assertRaises(ValueError):
            oracle.compatible(self.p, self.h, self.obs)
        p = fixture("returns")
        with self.assertRaises(ValueError):
            oracle.value(p, hypotheses(p)[0], point(p, 1, 2, 1))

    def test_general_matcher(self):
        options = [["a", "b"], ["other"]]
        for valid in (["b", "a"], ["other"]):
            self.assertTrue(oracle.match_basis(valid, options))
        for invalid in (["a"], ["a", "b", "other"], ["a", "a"], [1], [], None, ("other",)):
            self.assertFalse(oracle.match_basis(invalid, options))
        self.assertFalse(oracle.match_basis([], []))
        self.assertTrue(oracle.match_basis([], [[]]))


if __name__ == "__main__":
    unittest.main()
