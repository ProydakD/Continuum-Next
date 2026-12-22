"""Офлайн-проверка сравнения: не читаем ключ, не запускаем модель или пользовательскую память."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from experiments import comparison

ARCHIVE = Path(__file__).resolve().parents[1] / "artifacts" / "comparison-01"


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads((ARCHIVE / "plan.json").read_bytes())
        self.retrieval = json.loads((ARCHIVE / "retrieval.json").read_bytes())

    def test_same_inputs_and_reproducible_retrieval(self):
        self.assertEqual(self.plan, comparison.protocol(True))
        replay = comparison._continuum(self.plan)
        templates, questions = set(), {}
        for case, arm, ids, body in comparison.schedule(self.plan, self.retrieval):
            if arm == "continuum":
                row = replay["rows"][case["id"]]
                self.assertEqual(row["ids"], ids)
                self.assertEqual(row["states"], self.retrieval[arm]["rows"][case["id"]]["states"])
            content = body.pop("input")
            self.assertLessEqual(len(content.encode()), self.plan["max_input_bytes"])
            question = json.loads(content)["question"]
            self.assertEqual(questions.setdefault(case["id"], question), question)
            templates.add(comparison.fingerprint(body))
        self.assertEqual(len(templates), 1)
        self.assertEqual(len(questions), 18)

    def test_recalculate_without_live_access(self):
        with patch.object(comparison, "live_key", side_effect=AssertionError), \
                patch.object(comparison.pilot, "ask", side_effect=AssertionError):
            result = comparison.evaluate(ARCHIVE)
        self.assertEqual(result, json.loads((ARCHIVE / "summary.json").read_bytes()))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["model_calls"], self.plan["max_calls"])
        self.assertFalse(result["switch_gate_passed"])
        for arm in result["holdout"].values():
            self.assertEqual((arm["cases"], arm["missing"], arm["stale_accepts"]), (12, 0, 0))

    def test_new_run_uses_installed_core_and_rejects_an_unknown_protocol(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "new"
            with patch.object(comparison, "_palace", side_effect=RuntimeError("stop after plan")), \
                    self.assertRaisesRegex(RuntimeError, "stop after plan"):
                comparison.run(folder, folder, folder)
            plan = comparison._read_plan(folder)
            self.assertEqual(plan["core"], comparison.__version__)
            for core in ("unknown", comparison.ARCHIVED_CORE):
                (folder / "plan.json").write_text(json.dumps({**plan, "core": core}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "preregistration"):
                    comparison.check_use(folder)

    def test_natural_questions_and_replay_on_new_records(self):
        folder = ARCHIVE.with_name("comparison-02")
        plan = json.loads((folder / "plan.json").read_bytes())
        self.assertEqual(plan, comparison.protocol(True, "natural"))
        with patch.object(comparison, "live_key", side_effect=AssertionError), \
                patch.object(comparison.pilot, "ask", side_effect=AssertionError):
            report = comparison.evaluate(folder)
        self.assertEqual(report, json.loads((folder / "summary.json").read_bytes()))
        self.assertEqual((report["status"], report["model_calls"]), ("complete", 54))
        self.assertFalse(report["switch_gate_passed"])
        retrieval = json.loads((folder / "retrieval.json").read_bytes())
        replay = comparison._continuum(plan)
        titles = {n["id"]: n["title"].casefold() for n in plan["notes"]}
        self.assertEqual(sum(c["expected"]["repeat"] for c in plan["cases"]), 6)
        self.assertTrue({c["id"] for c in self.plan["cases"]}.isdisjoint(c["id"] for c in plan["cases"]))
        for case in plan["cases"]:
            self.assertEqual(case["split"], "holdout")
            self.assertEqual(case["query"], case["question"])
            # Заголовок отвлекающей записи может дословно совпадать с частью вопроса.
            self.assertNotIn(titles[case["target"]], case["query"].casefold())
            key = case["id"]
            for field in ("ids", "states"):
                self.assertEqual(replay["rows"][key][field], retrieval["continuum"]["rows"][key][field])

    def test_truncation_retries_bad_budget_and_changed_inputs(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "copy"
            shutil.copytree(ARCHIVE, folder)
            log = folder / "trials.jsonl"
            lines = log.read_bytes().splitlines()
            log.write_bytes(b"\n".join(lines[:-1]))
            result = comparison.evaluate(folder)
            self.assertEqual(result["status"], "incomplete")
            self.assertFalse(result["switch_gate_passed"])
            for edit in (dict(request="0" * 64), dict(input_tokens=1801), dict(output_tokens=385),
                         dict(answer={"answer": "unknown"}), dict(error="technical_error")):
                first = json.loads(lines[0]) | edit
                log.write_bytes(b"\n".join([json.dumps(first).encode(), *lines[1:]]))
                with self.assertRaises(ValueError):
                    comparison.evaluate(folder)
            log.write_bytes(b"\n".join([*lines, lines[-1]]))
            with self.assertRaisesRegex(ValueError, "unexpected calls"):
                comparison.evaluate(folder)
            self.plan["cases"][0]["expected"]["answer"] = "posthoc"
            (folder / "plan.json").write_text(json.dumps(self.plan), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "preregistration"):
                comparison.evaluate(folder)
