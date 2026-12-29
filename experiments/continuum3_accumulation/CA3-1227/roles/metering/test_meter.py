"""Проверки только собственного кода и обезличенных чисел. Запуск изолированно с -I."""
import json
import runpy
import unittest
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
m = runpy.run_path(str(HERE / "meter.py"))
rates = json.loads((LAB / "reg/rates.json").read_bytes())


def counts(i, c, o, r):
    return dict(inputTokens=i, cachedInputTokens=c, outputTokens=o,
                reasoningOutputTokens=r, cacheWriteInputTokens=0, totalTokens=i + o)


class MeterTest(unittest.TestCase):
    def test_pay_once(self):
        a, b = counts(100, 40, 10, 4), counts(110, 75, 12, 4)
        total = counts(210, 115, 22, 8)
        out = m["usage_totals"]([dict(last=a, total=a), dict(last=b, total=total)], total, rates)
        self.assertEqual(out["totalTokens"], 232)
        self.assertAlmostEqual(out["shadow_usd"], (95 * 8 + 115 * 0.4 + 22 * 40) / 1e6)
        self.assertAlmostEqual(out["cold_usd"], (210 * 8 + 22 * 40) / 1e6)

    def test_suppress_unpriced(self):
        for u in (counts(272001, 50, 20, 1),
                  dict(counts(10, 3, 5, 1), cacheWriteInputTokens=1),
                  dict(counts(10, 3, 5, 1), cachedInputTokens=None)):
            out = m["usage_totals"]([dict(last=u, total=u)], u, rates)
            self.assertIsNone(out["shadow_usd"])
            self.assertEqual(out["outputTokens"], u["outputTokens"])
        self.assertIsNone(m["usage_totals"]([], None, rates)["shadow_usd"])

    def test_mismatch_and_bounds(self):
        a = counts(5, 1, 4, 3)
        for bad in (counts(5, 6, 4, 3), counts(5, 1, 4, 5),
                    dict(a, totalTokens=12), counts(5, -1, 4, 2)):
            with self.assertRaises(ValueError):
                m["check_tokens"](bad)
        with self.assertRaisesRegex(ValueError, "cumulative mismatch"):
            m["usage_totals"]([dict(last=a, total=counts(6, 1, 4, 3))], a, rates)

    def test_overlap(self):
        result = m["calendar"]([dict(started_ms=a, ended_ms=b, wall_ms=b - a)
                                for a, b in ((1, 6), (3, 7), (9, 10))])
        self.assertEqual((result["work_ms"], result["span_ms"], result["active_ms"], result["peak"]),
                         (10, 9, 7, 2))

    def test_gate_boundaries(self):
        gate = m["tolerance"](1, 1.05)["price_limits_pct"]
        self.assertFalse(gate["0"]["cost_only_if_equal"])
        self.assertTrue(gate["5"]["cost_only_if_equal"])
        self.assertAlmostEqual(gate["10"]["min_D_over_B_success"], 1.05 / 1.10)
        self.assertEqual(gate["5"]["best_B_if_200_D"], 180)

    def test_tampering(self):
        directory = LAB / "reg/cal1"
        design = json.loads((directory / "design.json").read_bytes())
        job = json.loads((directory / "plan.jsonl").read_bytes().splitlines()[0])
        packet = LAB / "raw/cal1/packets" / job["id"][:20]
        raw = {f: (packet / f).read_bytes() for f in m["FILES"]}
        raw["patch.diff"] += b"\n"
        with self.assertRaisesRegex(ValueError, "hash patch.diff"):
            m["packet"](job, design, raw, rates, defaultdict(set))

    def test_ledger_reconciliation(self):
        doc = json.loads((HERE / "initial.json").read_bytes())
        ledger = (HERE / "initial.ledger.jsonl").read_bytes()
        self.assertEqual(m["digest"](ledger), doc["source_sha256"]["ledger"])
        self.assertEqual(m["digest"]((HERE / "meter.py").read_bytes()), doc["source_sha256"]["script"])
        rows = [r for r in map(json.loads, ledger.splitlines()) if r["state"] == "observed"]
        self.assertEqual(len(rows), doc["combined"]["priced"])
        for r in rows:
            self.assertEqual(r["pre_model_ms"] + r["model_ms"] + r["post_model_ms"], r["wall_ms"])
            self.assertEqual(sum(g["calls"] for g in r["groups"].values()), r["actions"])
            self.assertEqual(sum(g["writes"] for g in r["groups"].values()), r["writes"])
            for k in (*m["IO"], "shadow_usd"):
                self.assertAlmostEqual(sum(g[k] for g in r["groups"].values()), r[k])
            self.assertIsNone(r["cost_microusd"])
        avg = doc["forecast"]["calibration"]["field"]
        self.assertEqual(avg["5"]["total"]["jobs"], 5400)
        self.assertAlmostEqual(avg["5"]["total"]["shadow_usd"], 5 * avg["1"]["total"]["shadow_usd"])
        self.assertEqual(doc["runs"]["ref1"]["refusal_labels"], 4)
        self.assertEqual(doc["runs"]["ref1"]["groups"]["mem_write"]["errors"], 1)


if __name__ == "__main__":
    unittest.main()
