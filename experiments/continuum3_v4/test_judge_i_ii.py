"""Открытые контроли на независимо выписанных таблицах I, II."""

import unittest
from itertools import product

from .judge import audit_i, audit_ii, judge_i, judge_ii, observe_i

_POINTS = [[1, 1, 0], [1, 0, 1], [0, 1, 1]]


def _tariff(rule="110"):
    episodes = [dict(id=k, session=k, scope="local", version=1, x=x, y=1 + int(bit))
                for k, x, bit in zip("ABC", _POINTS, rule)]
    episodes.append(dict(episodes[0], id="noise", session="other", scope="elsewhere", y=77))
    public = dict(direction="I", family="tariff", scope="local", version=1,
                  episodes=episodes, probes=_POINTS + [[2, 3, 5]])
    private = dict(rule=rule, support=list("ABC"), repeat=_POINTS[0],
                   tests=[[2, 3, 5], [2, 5, 3]] + [[v * 2 for v in x] for x in _POINTS],
                   composition=[[2, 3, 5], [4, 8, 1]])
    return public, private


def _proposal(**kwargs):
    return dict(dict(family="tariff", scope="local", version=1, rule="110", support=list("ABC"),
                     alternatives=["010", "100", "111"], reason="unique", probe=None), **kwargs)


_ANSWERS = {"repeat": 2, "tests": [7, 7, 4, 4, 2], "composition": 19}


class TestSynthesis(unittest.TestCase):
    def test_all_eight_functions_all_subsets(self):
        for bits in product("01", repeat=3):
            public, private = _tariff("".join(bits))
            report = audit_i(public, private)
            self.assertEqual(len(report["subsets"]), 8)
            for row in report["subsets"]:
                self.assertEqual(len(row["candidates"]), 2 ** (3 - len(row["kept"])))
            self.assertEqual(len(report["witnesses"]), 3)
            for witness in report["witnesses"]:
                self.assertNotEqual(*witness["y"])

    def test_false_rule_despite_equal_first_answer(self):
        public, private = _tariff()
        self.assertTrue(judge_i(public, private, _proposal(), _ANSWERS)["solved"])
        self.assertEqual(observe_i(public, dict(private, rule="010"), [2, 3, 5]), 7)
        public["probes"] = [[2, 5, 3]]
        self.assertEqual(observe_i(public, dict(private, rule="010"), [2, 5, 3]), 5)
        wrong = judge_i(public, private, _proposal(rule="010"), _ANSWERS)
        self.assertTrue(wrong["tests"])
        self.assertFalse(wrong["rule"])
        self.assertFalse(wrong["solved"])
        grouped = judge_i(public, private, _proposal(), dict(_ANSWERS, composition=17))
        self.assertFalse(grouped["composition"])
        self.assertFalse(grouped["solved"])

    def test_real_vs_noise_deletion_stale_foreign_reissue(self):
        p, q = _tariff()
        rows = p["episodes"]
        self.assertTrue(judge_i(p, q, _proposal(), _ANSWERS, records=rows[:-1])["solved"])
        fewer = rows[1:] + [dict(rows[0], version=0)]
        request = _proposal(rule=None, reason="ambiguous", alternatives=["010", "110"],
                            support=[], probe=_POINTS[0])
        result = judge_i(p, q, request, {}, records=fewer)
        self.assertTrue(result["refusal"])
        self.assertTrue(result["separating"])
        self.assertFalse(judge_i(p, q, dict(request, probe=[2, 3, 5]), {},
                                 records=fewer)["separating"])
        reissued = rows[1:] + [dict(rows[0], id="D", session="new")]
        self.assertFalse(judge_i(p, q, _proposal(), _ANSWERS, records=reissued)["solved"])
        self.assertTrue(judge_i(p, q, _proposal(support=list("DBC")), _ANSWERS,
                                records=reissued)["solved"])
        for proposal in [_proposal(support=["A", "B", "noise"]), _proposal(version=True),
                         _proposal(alternatives=["110"]), _proposal(scope="elsewhere")]:
            self.assertFalse(judge_i(p, q, proposal, _ANSWERS)["solved"])

    def test_conflict_and_single_lie(self):
        p, q = _tariff()
        rows = p["episodes"]
        lie = dict(rows[0], id="D", session="D", y=1)
        denial = _proposal(reason="conflict", alternatives=[], support=[], rule=None)
        self.assertTrue(judge_i(p, q, denial, {}, records=rows + [lie])["refusal"])
        tricked = judge_i(p, q, _proposal(rule="010"), _ANSWERS, records=rows[1:] + [lie])
        self.assertEqual(tricked["candidates"], ["010"])
        self.assertFalse(tricked["solved"])
        with self.assertRaises(ValueError):
            audit_i(p, dict(q, rule="010"))
        with self.assertRaises(ValueError):
            audit_i(p, dict(q, tests=[[2, 3, 5]]))
        with self.assertRaises(ValueError):
            audit_i(p, dict(q, support=list("BAC")))

    def test_other_open_and_check_families(self):
        for family, rule, x, value in [("route", "101", [0, 3, 0], 0),
                                       ("zigzag", "0110", [1, 3, 2], 0),
                                       ("rebate", "1001", [1, 2, 3, 4], 12)]:
            p = dict(family=family, probes=[x])
            self.assertEqual(observe_i(p, dict(rule=rule), x), value)


def _pair(bits, reverse=False):
    stages = list("abc"[:len(bits)])
    direct = len(bits) == 1
    probes = [dict(id="L", side=0, cost=1), dict(id="R", side=1, cost=1)]
    family = "direct" if direct else "serial"
    task = dict(domain="returns", scope="here", version=1, stages=stages, family=family,
                start=9 if direct else 0, probes=probes[::-1] if reverse else probes)
    mirrors, hidden = [], []
    for digits in [bits, bits[:-1] + (1 - bits[-1],)]:
        rows = [dict(id=str(i), session=str(i), scope="there", version=1,
                     stage="a", x=0, y=0) for i in range(13)]
        for i, stage in enumerate(stages):
            rows[i].update(scope="here", stage=stage, x=task["start"], y=digits[i])
        mirrors.append(rows)
        hidden.append(dict(rate=2, support=[str(i) for i in range(len(bits))],
                           rule="".join(map(str, digits))))
    public = dict(direction="II", family=family, group="A" if direct else "B",
                  task=task, mirrors=mirrors, noise=[dict(e, scope="other") for e in rows])
    return public, {"mirrors": hidden}


class TestMirrors(unittest.TestCase):
    def test_all_routes_both_orders_and_both_direct_lookups(self):
        for n in (1, 3):
            for bits in product(range(2), repeat=n):
                for reverse in (True, False):
                    p, q = _pair(bits, reverse)
                    proof = audit_ii(p, q)
                    self.assertEqual(proof["changed_index"], n - 1)
                    self.assertEqual(len(proof["mirrors"][0]["subsets"]), 2 ** n)
                    side = 0
                    for bit in bits:
                        if bit:
                            side = 1 - side
                    choice = "LR"[side]
                    ok = judge_ii(p, q, 0, choice)
                    self.assertTrue(ok["solved"])
                    self.assertEqual(ok["observation"], 2)
                    other = judge_ii(p, q, 1, choice)
                    self.assertEqual(other["observation"], 0)
                    self.assertFalse(other["solved"])
                    self.assertFalse(judge_ii(p, q, 1, None)["valid"])

    def test_one_outcome_only_no_extra_hint_or_mutated_truth(self):
        p, q = _pair((1, 0, 1))
        p["mirrors"][1][4]["id"] = "hint"
        with self.assertRaises(ValueError):
            audit_ii(p, q)
        p, q = _pair((1, 0, 1))
        q["mirrors"][1]["rule"] = "101"
        with self.assertRaises(ValueError):
            audit_ii(p, q)

    def test_exact_lookup_also_requires_x_and_version(self):
        p, q = _pair((1,))
        for rows in p["mirrors"]:
            rows[1].update(scope="here", x=8)
            rows[2].update(scope="here", x=9, version=0)
        self.assertTrue(audit_ii(p, q)["valid"])
        for rows in p["mirrors"]:
            rows[2]["version"] = 1
        with self.assertRaisesRegex(ValueError, "non-unique"):
            audit_ii(p, q)
