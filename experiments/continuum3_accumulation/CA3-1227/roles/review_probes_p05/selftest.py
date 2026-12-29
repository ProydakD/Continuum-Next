"""Малые проверки предиката и сверки на синтетических метках, без bridge и контейнеров."""
import copy
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import secondary  # noqa: E402

p = secondary.p


def synthetic():
    return dict(step=10, slot=1, key_sha="a" * 64, task="b" * 64, judge="c" * 64,
                edits={arm: str(i) * 64 for i, arm in enumerate(p.ARMS)}, probes="d" * 64,
                original={"cases": 14}, expect=dict(S="missing", M="extra", P="fail"), clear=True,
                targets=[{"case": i, "tag": tag, "mark": 1000, "loc": ("e" * 64 if i <= 6 else None)}
                         for i, tag in enumerate(p.TAGS, 1)])


def receipt(reg, rep, arm, primary):
    if arm == "P":
        obs = dict(judge=reg["judge"], total=14, observed="f" * 64, failed=int(not primary), invalid=False,
                   success=int(primary), reason="pass" if primary else "diagnostics")
    else:
        items = [dict(mark=v["mark"], loc=v["loc"], flags=[]) for v in reg["targets"]]
        if arm == "S":
            items[0]["mark"] -= 1
        if arm == "M":
            items[1]["mark"] += 1
        obs = dict(cases=items, observed=p.sha(p.encode(items)))
    return dict(binding=p.bind(reg, rep, arm), evidence=obs, result=p.verdict(reg, arm, obs), start_ms=1, elapsed_ms=0)


class Offline(unittest.TestCase):
    def setUp(self):
        self.reg = synthetic()
        self.rows = [receipt(r, n, a, primary=False) for r, n, a in p.schedule([self.reg])]

    def mask(self):
        return p.calculate([self.reg], self.rows)

    def test_primary_both_directions(self):
        self.assertEqual(len(self.mask()["selected"]), 1)
        self.rows = [receipt(r, n, a, primary=True) for r, n, a in p.schedule([self.reg])]
        self.assertEqual(len(self.mask()["selected"]), 1)

    def test_digest_instability(self):
        self.rows[-1]["result"]["observed"] = self.rows[-1]["evidence"]["observed"] = "9" * 64
        self.assertEqual(self.mask()["slots"][0]["reasons"], ["P:unstable"])

    def test_technical(self):
        for row in (self.rows[1], self.rows[6]):
            row["evidence"] = {"technical": "bridge"}
            row["result"] = p.technical(8, "bridge")
        self.assertEqual(self.mask()["slots"][0]["reasons"], ["R:technical"])

    def test_review_and_autofix(self):
        reg = self.reg
        evidence = self.rows[1]["evidence"]
        evidence["cases"][1]["flags"] = ["autofix"]
        self.assertEqual(p.verdict(reg, "A", evidence)["status"], "fail")
        evidence["cases"][0]["flags"] = ["fatal"]
        self.assertEqual(p.verdict(reg, "A", evidence)["status"], "review")

    def test_not_just_any_failure(self):
        self.reg["expect"]["M"] = "missing"
        self.assertEqual(self.mask()["slots"][0]["reasons"], ["M:no-registered-reason"])

    def test_disputed(self):
        self.reg["clear"] = False
        self.assertFalse(self.mask()["selected"])

    def test_reject_incomplete_or_reordered(self):
        lost = self.rows.pop()
        with self.assertRaises(ValueError):
            self.mask()
        self.rows.insert(0, lost)
        with self.assertRaises(ValueError):
            self.mask()

    def test_reject_claimed_success(self):
        self.rows[0]["result"]["status"] = "pass"
        with self.assertRaises(ValueError):
            self.mask()

    def test_reduction(self):
        sample = dict(count=2, positions=[[1, 2], [2, 1]], tag="scope", input={"rule": "synthetic"})
        diagnostic = dict(ruleId="synthetic", severity=2, message="test", line=2, column=1)
        pair = [diagnostic, dict(diagnostic, line=1, column=2)]
        target, = secondary.targets([sample])
        self.assertEqual(p.compare(target, secondary.reduced(sample, pair)), ("pass", None))
        self.assertEqual(p.compare(target, secondary.reduced(sample, pair[:1])), ("fail", "missing"))
        self.assertEqual(p.compare(target, secondary.reduced(sample, [diagnostic] * 2)), ("fail", "position"))
        ref = copy.deepcopy(pair)
        ref[0]["fix"] = {"range": [0, 0]}
        self.assertEqual(p.compare(target, secondary.reduced(sample, ref)), ("fail", "autofix"))
        del sample["positions"]
        previous, = secondary.targets([sample])
        self.assertEqual(p.compare(previous, secondary.reduced(sample, ref)), ("pass", None))
        self.assertNotIn("message", secondary.reduced(sample, pair))

    def test_pair_matrix(self):
        table = json.loads((HERE / "pairing.json").read_bytes())
        cells = {(i, j): code for i, row in enumerate(table["matrix"], 1) for j, code in enumerate(row, 1)}
        self.assertEqual(len(cells), 64)
        self.assertEqual({k: v for k, v in cells.items() if v != "-"},
                         {(i, j): value for i, j, value, _ in table["pairs"]})


if __name__ == "__main__":
    unittest.main()
