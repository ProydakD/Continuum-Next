from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next.ledger import canonical
from experiments import pilot, relay_v2 as relay
from experiments.relay_v2_cases import ARMS, MODELS, cases


class RelayV2Tests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="relay-v2-")
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name) / "panel"

    def trials(self):
        return [json.loads(row) for row in (self.folder / "trials.jsonl").read_bytes().splitlines()]

    def test_schedule_and_oracle(self):
        panel = cases()
        self.assertEqual(len(panel), 8)
        for arm in ARMS:
            order = Counter(c["order"].index(arm) for c in panel)
            self.assertEqual(order, {i: 2 for i in range(4)})
            expected = [pilot.SECOND_READER] * 4 if arm == "single" else [pilot.MODEL, pilot.SECOND_READER] * 2
            self.assertEqual(MODELS[arm], expected)
        pairs = Counter((a, b) for c in panel for a, b in zip(c["order"], c["order"][1:]))
        self.assertEqual(pairs, {(a, b): 2 for a in ARMS for b in ARMS if a != b})
        # Ручная сверка граничной нагрузки, отсутствия вариантов и выбора среди двух.
        self.assertEqual(panel[0]["oracle"]["D"],
                         {"selected": "S", "alternatives": ["P", "Q"], "source": "qa-173", "test": "blue"})
        self.assertEqual(panel[2]["oracle"]["D"]["selected"], "NONE")
        self.assertEqual(panel[6]["oracle"]["D"],
                         {"selected": "P", "alternatives": ["T"], "source": "qa-275", "test": "red"})

    def test_transport_public_revisions_and_offline_audit(self):
        with patch.object(relay, "live_key") as key, patch.object(pilot, "ask") as ask:
            result = relay.run(self.folder)
            self.assertEqual(relay.audit(self.folder), result)
            self.assertEqual(result["mode"], "fixture")
            self.assertEqual(result["audit"]["tasks"], 32)
            self.assertEqual(result["audit"]["events"], 224)
            self.assertEqual(result["model_calls"], 0)
            self.assertEqual(result["missing_stages"] + result["wrong_stages"], 0)
            trials = self.trials()
            self.assertEqual(len(trials), 128)
            for record in trials:
                body = record["request"]
                self.assertFalse(body["store"])
                self.assertFalse({"tools", "previous_response_id", "conversation"} & body.keys())
                self.assertNotIn("oracle", body["input"])
                self.assertLessEqual(len(canonical(body).encode()), relay.INPUT_BYTES)
                self.assertEqual(body["max_output_tokens"], pilot.LIMIT)
                self.assertEqual("jobs" in body["input"], record["stage"] == "D")
                prior = json.loads(body["input"])["previous_public_data"]
                if record["stage"] == "A":
                    self.assertEqual(prior, {})
                if record["stage"] != "D":
                    continue
                self.assertEqual(record["revision"], 7)
                if record["arm"] == "memo":
                    self.assertEqual(set(prior), {"memo"})
                elif record["arm"] == "journal":
                    self.assertEqual([e["revision"] for e in prior["journal"]], list(range(1, 8)))
                else:
                    self.assertEqual(prior["attempts"][0]["status"], "failed")
                    supported = sorted(r["id"] for r in prior["claims"]
                                       if r["id"] in relay.BUILDS and r["state"] == "supported")
                    self.assertEqual(supported, cases()[record["case"] - 1]["oracle"]["C"]["usable"])
            with self.assertRaises(FileExistsError):
                relay.run(self.folder, live=True)
            trials[1]["request"]["input"] = "{}"
            (self.folder / "trials.jsonl").write_text("".join(canonical(t) + "\n" for t in trials), encoding="utf-8")
            with self.assertRaisesRegex(pilot.PilotError, "public_input_mismatch"):
                relay.audit(self.folder)
            key.assert_not_called()
            ask.assert_not_called()

    def test_stubbed_failure_keeps_costs_wrong_answers_and_missing_stages(self):
        case = cases()[0]
        secret = "stand-in-only"

        def fake_ask(body, key, record):
            self.assertTrue((self.folder / "plan.json").is_file())
            self.assertEqual(key, secret)
            if record["arm"] != "mixed":
                raise pilot.PilotError("http_503")
            record.update(model=body["model"], input_tokens=101, output_tokens=23)
            if record["stage"] == "D":
                return {"selected": "T", "alternatives": [], "source": "wrong", "test": "red"}
            return relay.fixture(case, record["stage"])

        with patch.object(relay, "live_key", return_value=secret), patch.object(pilot, "ask", fake_ask), \
                patch("builtins.print"):
            result = relay.run(self.folder, live=True)
        with patch.object(pilot, "ask") as ask, patch.object(relay, "live_key") as key:
            self.assertEqual(result, relay.audit(self.folder))
            ask.assert_not_called()
            key.assert_not_called()
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["error"], "http_503")
        self.assertEqual(result["model_calls"], 5)
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["wrong_stages"], 1)
        self.assertEqual(result["missing_stages"], 124)
        self.assertEqual(result["unknown_usage"], 1)
        self.assertEqual((result["input_tokens"], result["output_tokens"]), (404, 92))
        self.assertEqual(result["arms"]["mixed"]["D_mistakes"],
                         {"blocked_choice": 1, "omitted_options": 3, "wrong_source": 1, "unjustified_retry": 1})
        self.assertEqual(result["paired_D"]["single"]["missing"], 8)
        self.assertNotIn(secret, (self.folder / "trials.jsonl").read_text(encoding="utf-8"))
        trials = self.trials()
        trials[0]["answer"]["P"] = []
        (self.folder / "trials.jsonl").write_text("".join(canonical(t) + "\n" for t in trials), encoding="utf-8")
        with self.assertRaisesRegex(pilot.PilotError, "publication_mismatch"):
            relay.audit(self.folder)

    def test_only_explicit_live_flag_allowed_and_no_call_over_budget(self):
        with patch.object(relay, "live_key") as key, patch.object(pilot, "ask") as ask, \
                patch("sys.stderr"), patch("builtins.print"):
            with self.assertRaises(SystemExit):
                relay.main(["--output", str(self.folder), "--liv"])
            with self.assertRaises(SystemExit):
                relay.main(["--audit", str(self.folder), "--live"])
            with patch.object(relay, "INPUT_BYTES", 1):
                result = relay.run(self.folder, live=True)
                self.assertEqual(result["error"], "input_limit")
                self.assertEqual(result["model_calls"], 0)
                self.assertEqual(result["missing_stages"], 128)
            key.assert_not_called()
            ask.assert_not_called()
