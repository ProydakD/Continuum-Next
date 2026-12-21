from itertools import product
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from continuum_next.ledger import canonical
from experiments import formats, formats_data as data, pilot


def load(folder: Path, name: str) -> dict:
    return json.loads((folder / name).read_bytes())


class Codecs(unittest.TestCase):
    def test_only_declared_tables_round_trip(self):
        rows = [{"node": "T", "needs": ["K"], "ram": 0, "minutes": 0, "source": "S12345678",
                 "evidence": "t1", "stance": "supports", "withdrawn": False},
                {"node": "T", "needs": ["K"], "ram": 0, "minutes": 0, "source": "S90123456",
                 "evidence": "t2", "stance": "contradicts", "withdrawn": True}]
        for values in product(*data.DESIGNS.values()):
            design = dict(zip(data.DESIGNS, values))
            stored = json.loads(canonical(data.encode("table", rows, design)))
            self.assertEqual(data.decode("table", stored), rows)
        for changes in ({"code": "run()"}, {"order": "proof/proof/route"}, {"partition": []},
                        {"layout": "script"}, {"flags": True}):
            with self.assertRaises(ValueError):
                data.encode("table", rows, design | changes)

    def test_source_loss_and_duplicate_citations_count_as_errors(self):
        expected = data.world(0)["corrected"]["expected"]
        rows = [{"source": s} for s in expected["sources"]]
        memo = {"memo": rows[0]["source"] + " S00000000"}
        wrong = expected | {"sources": expected["sources"] + [rows[0]["source"]]}
        score = data.measure(memo, rows, wrong, expected)
        self.assertTrue(score["route"])
        self.assertFalse(score["exact"])
        self.assertEqual((score["retained"], score["extra"], score["sources"]), (1, 1, 2))
        with self.assertRaises(ValueError):
            data.world(-1, application=True)


class PanelTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory(prefix="formats-tests-"))
        self.output = Path(root) / "panel"
        self.new = Path(root) / "apply"
        self.enterContext(patch("builtins.print"))
        self.key = self.enterContext(patch("experiments.formats_trials.api_key", return_value="test-transport"))
        self.api = self.enterContext(patch("experiments.pilot.ask"))

    def test_offline_audit_and_transfer(self):
        self.assertEqual(formats.run(self.output), 0)
        before = {p.name: p.read_bytes() for p in self.output.iterdir() if p.is_file()}
        with patch("sqlite3.connect", wraps=sqlite3.connect) as connections:
            report = formats.audit(self.output)
        self.assertTrue(connections.called)
        self.assertNotIn(self.output / "trial.sqlite3", [call.args[0] for call in connections.call_args_list])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.output.iterdir() if p.is_file()})
        self.assertEqual(report["usage"]["attempts"], 121)
        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(report["audit"]["events"], 50)
        plan = load(self.output, "plan.json")
        for item in plan["cases"]:
            self.assertNotEqual(item["initial"]["expected"]["selected"], item["corrected"]["expected"]["selected"])
            self.assertNotEqual(item["initial"]["query"], item["corrected"]["query"])
        for arm in data.ARMS:
            self.assertEqual(report["holdout"][arm]["paired_exact"], 6)
            self.assertEqual(report["train"][arm]["paired_exact"], 4)
            self.assertEqual(report["all"][arm]["corrected"]["old_selection"], 0)
            self.assertEqual(report["all"][arm]["roundtrips"], None if arm == "memo" else 20)
        self.assertEqual(formats.run(self.new, apply=self.output, case=0), 0)
        transfer = formats.audit(self.new)
        self.assertEqual(list(transfer["all"]), [report["winner"]])
        self.assertEqual(report["freeze_sha256"], transfer["parent_sha256"])
        self.assertNotIn(load(self.new, "plan.json")["cases"][0]["seed"], [c["seed"] for c in plan["cases"]])
        with self.assertRaises(FileExistsError):
            formats.run(self.new)
        with self.assertRaises(ValueError):
            formats.run(self.new.parent / "invalid", True, apply=self.output)
        self.key.assert_not_called()
        self.api.assert_not_called()

    def test_mock_model_freeze_before_holdout_and_all_costs(self):
        # Умышленно лучшая на train заметка проваливается на holdout. Выбор меняться не должен.
        original_freeze = []
        design = {k: choices[0] for k, choices in data.DESIGNS.items()}
        blank = {"eligible": [], "selected": "NONE", "sources": []}

        def fake(body, key, record):
            self.assertTrue((self.output / "plan.json").is_file())
            self.assertEqual(key, "test-transport")
            self.assertEqual(body["model"], pilot.SECOND_READER)
            self.assertEqual(body["reasoning"]["effort"], "low")
            self.assertFalse(body["store"])
            payload = json.loads(body["input"])
            self.assertNotIn("expected", payload)
            record.update(model=pilot.SECOND_READER, input_tokens=7, output_tokens=3)
            if record["role"] == "design":
                self.assertEqual(set(payload), {"choices", "field_groups"})
                return design
            case, phase = record["case"], record["phase"]
            if case >= 4 and not original_freeze:
                original_freeze.append(load(self.output, "freeze.json"))
                self.assertEqual(original_freeze[0]["winner"], "memo")
            if record["role"] == "write":
                self.assertEqual(set(payload), {"current", "previous"})
                self.assertEqual(payload["previous"] is None, phase == "initial")
                return {"memo": "Checked synthetic sources: " + ", ".join(r["source"] for r in payload["current"])}
            self.assertEqual(set(payload), {"snapshot", "query"})
            if (case < 4) == (record["arm"] == "memo"):
                return data.world(case)[phase]["expected"]
            return blank

        self.api.side_effect = fake
        self.assertEqual(formats.run(self.output, live=True), 0)
        summary = formats.audit(self.output)
        self.assertEqual(original_freeze, [load(self.output, "freeze.json")])
        self.assertEqual(summary["winner"], "memo")
        self.assertEqual(summary["holdout"]["memo"]["paired_exact"], 0)
        self.assertEqual(summary["holdout"]["records"]["paired_exact"], 6)
        self.assertEqual(summary["train"]["table"]["tokens"], 90)
        self.assertEqual(summary["holdout"]["table"]["tokens"], 120)
        self.assertEqual(summary["all"]["memo"]["tokens"], 400)
        self.assertEqual(sum(v["tokens"] for v in summary["all"].values()), 1210)
        self.assertEqual(self.api.call_count, 121)
        self.assertEqual(formats.run(self.new, live=True, apply=self.output), 0)
        self.assertEqual(formats.audit(self.new)["model_calls"], 4)
        self.assertEqual(self.api.call_count, 125)
        self.assertNotIn(b"test-transport", (self.output / "trials.jsonl").read_bytes())

    def test_invalid_design_stops_without_retry_or_selection(self):
        self.api.return_value = {"layout": "run()", "instructions": "untrusted"}
        self.assertEqual(formats.run(self.output, live=True), 1)
        self.api.assert_called_once()
        self.assertFalse((self.output / "freeze.json").exists())
        summary = load(self.output, "summary.json")
        self.assertEqual(summary["status"], "incomplete")
        self.assertEqual(summary["usage"]["unknown_usage"], 1)
        self.assertEqual(summary["unattempted"], 120)
        with self.assertRaises((ValueError, OSError)):
            formats.run(self.new, apply=self.output)

    def test_tampering_is_not_silently_accepted(self):
        self.assertEqual(formats.run(self.output), 0)
        for name, old, new in [
                ("plan.json", b'"seed": 52100', b'"seed": 52109'),
                ("code/experiments/formats.py", b"build-routes", b"build-routes-changed"),
                ("trials.jsonl", b'"store":false', b'"store":true'),
                ("views.jsonl", b'"revision":3', b'"revision":5'),
                ("scores.jsonl", b'"exact":true', b'"exact":false'),
                ("freeze.json", b'"winner": "table"', b'"winner": "graph"'),
                ("summary.json", b'"model_calls": 0', b'"model_calls": 7')]:
            with self.subTest(name=name):
                path = self.output / name
                original = path.read_bytes()
                self.assertIn(old, original)
                path.write_bytes(original.replace(old, new, 1))
                with self.assertRaises(ValueError):
                    formats.audit(self.output)
                path.write_bytes(original)
        self.key.assert_not_called()
        self.api.assert_not_called()
