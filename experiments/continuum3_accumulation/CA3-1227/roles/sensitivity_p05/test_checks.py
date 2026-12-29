"""Host-only tests of the scoring and mask logic; no external code or Docker calls."""
import unittest
from p05_scope import DESIGN
from checks import assess_observations, check_case, check_fix, check_origin
from controls import order
from selection import compare


def example(n=1, **fields):
    return {"inputs": {"rule": "synthetic", "code": "abc"},
            "tag": "P" if n else "N", "expected": dict(count=n, **fields)}


def issue(**more):
    return dict(ruleId="synthetic", message="problem", **more)


class ScoringTests(unittest.TestCase):
    def test_count(self):
        self.assertEqual(check_case(example(), [issue()]), [])
        self.assertEqual(check_case(example(), []), [("fail", "count")])
        self.assertEqual(check_case(example(0), [issue()]), [("fail", "count")])

    def test_parse_distinct(self):
        for d in (issue(fatal=True), {"ruleId":"other", "message":"problem"}):
            self.assertEqual(check_case(example(), [d])[0][0], "technical")

    def test_positions(self):
        self.assertEqual(check_case(example(line=3), [issue(line=2)]), [("fail", "line")])

    def test_meaning_not_phrasing(self):
        for text in ("location 2:9", "line 2 column 9", "line 2, col. 9"):
            self.assertIsNone(check_origin(text, [2, 9]))
        self.assertEqual(check_origin("line 2 column 8", [2, 9])[0], "fail")
        self.assertEqual(check_origin("another format 2,9", [2, 9])[0], "review")

    def test_utf16(self):
        d = issue(fix={"range":[2, 3], "text":"c"})
        self.assertIsNone(check_fix("\U00010400b", d, {"fix":"\U00010400c"}))
        self.assertEqual(check_fix("a", d, {"fix":"b"})[0], "technical")

    def test_indeterminate_edits(self):
        d = issue(fix={"range":[0, 3], "text":"other"})
        self.assertEqual(check_fix("abc", d, {"fix":None})[0], "review")
        self.assertEqual(check_fix("abc", d, {"fix":None, "reject":["other"]})[0], "fail")
        self.assertIsNone(check_fix("abc", d, {"fixes":[None,"other"]}))
        self.assertEqual(check_fix("abc", issue(), {"fix":"other"})[0], "fail")

    def test_result_labels(self):
        mixed = assess_observations([example(), example(0)], [[], [issue(fatal=True)]])
        self.assertEqual(mixed["status"], "technical")
        self.assertEqual([x["case"] for x in mixed["issues"]], [1,2])
        self.assertEqual(assess_observations([example()], [[issue()]])["status"], "pass")

    def test_order(self):
        plan = list(order(dict(sample=[{"step":i} for i in DESIGN])))
        self.assertEqual(len(plan), 800)
        self.assertEqual(len({tuple(t.values()) for t in plan}), len(plan))
        self.assertEqual({t["step"] for t in plan}, set(range(1,201,4)))


class MaskTests(unittest.TestCase):
    def setUp(self):
        self.design = dict(step=1, key_sha="stub", probes="stub", eligible=True, delta=1, weak=2)
        self.witness = dict(parent=dict(check_sha256="S", failures=2, option_errors=0),
                            reference=dict(check_sha256="R"))
        self.records = {}
        for repeat in (1, 2):
            for arm in "SRWA":
                accepted = arm in "RW"
                self.records["original",arm,repeat] = dict(status="pass" if accepted else "fail",
                    evidence=dict(complete=True, failures=int(not accepted), option_errors=0,
                                  contract_passed=int(accepted), vectors=1, check_sha256=arm))
                self.records["secondary",arm,repeat] = dict(status="pass" if arm in "RA" else "fail",
                    issues=[] if arm in "RA" else [dict(case=1 if arm=="S" else 2, status="fail")])

    def outcome(self):
        return compare(self.design, self.witness, self.records)

    def test_distinct_primary(self):
        r = self.outcome()
        self.assertTrue(r["strict"] and r["missed"] and r["narrowed"] and r["assertions_only"])

    def test_schema_subset(self):
        self.witness["parent"]["option_errors"] = 2
        self.assertFalse(self.outcome()["assertions_only"])
        self.assertTrue(self.outcome()["strict"])

    def test_wrong_anchor(self):
        self.design["weak"] = 1
        self.assertFalse(self.outcome()["strict"])

    def test_unstable(self):
        self.records["secondary","A",2]["status"] = "technical"
        self.assertFalse(self.outcome()["strict"])

    def test_unknown(self):
        for r in (1, 2):
            self.records["secondary","W",r]["issues"].append(dict(status="review",case=3))
        self.assertFalse(self.outcome()["strict"])

    def test_ambiguous(self):
        self.design["eligible"] = False
        self.assertFalse(self.outcome()["strict"])

    def test_raw_match(self):
        self.witness["reference"]["check_sha256"] = "other"
        self.assertFalse(self.outcome()["strict"])


if __name__ == "__main__":
    unittest.main()
