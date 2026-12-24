"""Открытый стенд: изоляция, честные отказы, версия оплаты и повторный запуск."""
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from experiments.cn_comparison import cases, judge, protocol, sandbox
from experiments.cn_comparison.__main__ import previous_rows, run, schedule, trial


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.cfg = Namespace(reader=False, mode="shared", tasks=4)

    def test_isolation(self):
        with patch.dict("os.environ", {"API_KEY": "should-not-be-sent", "PYTHONPATH": "foreign"}):
            self.assertFalse({"API_KEY", "PYTHONPATH"} & sandbox.environment(self.root).keys())
        self.assertEqual(sandbox.environment(self.root)["HOME"], str(self.root))
        case = next(cases.projects())
        view = cases.visible(case, {"task_id": "id", "encoder_tokens": 2})
        self.assertEqual(view["history"], {})
        self.assertEqual(set(view), {"current", "history"})

    def test_cost_envelope(self):
        plan = json.loads(protocol.PLAN_PATH.read_bytes())
        self.cfg.reader = True
        arms = [f"B{i}" for i in range(10)]
        self.assertEqual(protocol.limits(plan, self.cfg, arms, {"max_usd_each": 0.05})["api_calls"], 40)
        for price in (-1, float("nan"), 1):
            with self.assertRaises(ValueError):
                protocol.limits(plan, self.cfg, arms, {"max_usd_each": price})
        with self.assertRaises(ValueError):
            protocol.limits(plan, self.cfg, arms * 2, {"max_usd_each": 0.001})

    def test_open_program_and_judge_separate(self):
        for case, truth in zip(cases.projects(), judge.answers(4), strict=True):
            view = cases.visible(case, {})
            choice = cases.choose(view)
            self.assertEqual(truth["correct"], [cases.code(cases.parse(json.dumps(choice)))])
        for bad in ('{"action":"xxx"}', '{"action":"use","action":"recheck","field":"x","reason":"type"}',
                    'not JSON', '{"action":"use","field":"x","reason":"type","debug":1}'):
            with self.assertRaises(ValueError):
                cases.parse(bad)

    def test_note_and_fragment_are_not_the_same_filter(self):
        case = list(cases.projects())[2]
        for arm, expected in (("B2", "blocked"), ("B2-fragment", "use:stock:guaranteed")):
            root = self.root / arm
            root.mkdir()
            row = {"manifest_sha256": "test"}
            trial(self.cfg, root, case, arm, arm, row, self.root / f"{arm}.json")
            self.assertEqual(row["first"], "use:stock:guaranteed")
            self.assertEqual(row["final"], expected)
            self.assertEqual(row["status"], "ok")

    def test_stale_first_action_preserved(self):
        case = list(cases.projects())[1]
        decision = dict(action="use", field="count", reason="guaranteed")
        row = {"manifest_sha256": "test"}
        with patch.object(cases, "choose", return_value=decision):
            trial(self.cfg, self.root, case, "B2", "test", row, self.root / "proof.json")
        self.assertEqual(json.loads((self.root / "proof.json").read_bytes())["choice"], decision)
        self.assertEqual(row["first"], "use:count:guaranteed")
        self.assertEqual(row["filtered"], "blocked")

    def test_resume_without_new_assignment_and_reject_unknown_cost(self):
        out = self.root / "demo"
        self.cfg.directory, self.cfg.command = out, "run"
        plan = dict(series="test", order=[["B0"]], reader={}, limits=dict(seconds=130, peak_bytes=512 << 20))
        self.assertEqual(run(self.cfg, plan)["errors"], 0)
        self.cfg.command = "resume"
        with patch("experiments.cn_comparison.__main__.trial", side_effect=AssertionError):
            self.assertEqual(run(self.cfg, plan)["rows"], 1)
        with self.assertRaises(ValueError):
            run(self.cfg, {**plan, "model": "changed"})
        ledger = out / "trials.jsonl"
        row = json.loads(ledger.read_bytes())
        self.assertEqual(row["assignment"], next(schedule(plan))[2])
        for key, value in (("usd", None), ("arm", "B7"), ("step", 3)):
            ledger.write_bytes(sandbox.packed({**row, key: value}))
            with self.assertRaises(ValueError):
                previous_rows(ledger, plan, row["manifest_sha256"])

    def test_interruption_requires_reconciliation(self):
        out = self.root / "demo"
        self.cfg.directory, self.cfg.command = out, "run"
        plan = dict(series="test", order=[["B0"]], reader={}, limits=dict(seconds=130, peak_bytes=512 << 20))
        with patch("experiments.cn_comparison.__main__.trial", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                run(self.cfg, plan)
        self.cfg.command = "resume"
        with self.assertRaisesRegex(ValueError, "interrupted"):
            run(self.cfg, plan)
