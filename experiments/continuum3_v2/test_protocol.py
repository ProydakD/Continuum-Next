"""Проверки независимости и отказа до сетевого транспорта."""
from copy import deepcopy
from importlib.util import find_spec
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import budget, cycle, decision, metrics, organization, reader, trial
from .executor import Participant
from .protocol import digest, encode, generate, load, note, parse_note, save, schedule, verify_pair


class Transmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = schedule("open", "test", 2)[0]
        cls.world = generate(cls.spec)
        cls.trace = trial.reference(cls.spec)

    def test_strict_journal_and_old_measurements(self):
        trial.audit_trace(self.world, self.trace)
        trace = deepcopy(self.trace)
        trace["receipts"]["base"]["events"][1]["actor"] = "changed"
        with self.assertRaisesRegex(ValueError, "event drift"):
            trial.audit_trace(self.world, trace)
        trace = deepcopy(self.trace)
        trace["changed"]["rules"].extend(trace["snapshots"][-1]["rules"])
        with self.assertRaisesRegex(ValueError, "retained rule"):
            trial.audit_trace(self.world, trace)
        trace = deepcopy(self.trace)
        trace["episodes"][0]["rows"][-1]["id"] = trace["episodes"][0]["rows"][0]["id"]
        with self.assertRaisesRegex(ValueError, "admission drift"):
            trial.audit_trace(self.world, trace)

    def test_packets_only_differ_in_early_rule(self):
        views = cycle.packets(self.world, self.trace, complete=True)
        self.assertEqual(parse_note(note(views["C"]["rules"])), views["C"]["rules"])
        self.assertEqual(verify_pair(views["C"], views["E"]), digest(views["B"]["history"]))
        for key in ("memo", "label", "rules", "history"):
            bad = deepcopy(views["E"])
            bad[key] = {"memo": "first verified", "label": "recheck", "rules": views["C"]["rules"],
                        "history": list(reversed(bad["history"]))}[key]
            with self.assertRaises(ValueError):
                verify_pair(views["C"], bad)
        bodies = {k: reader.request(views[k]) for k in ("C", "E", "changed")}
        for mutation in ({"max_output_tokens": 777}, {"instructions": "use first"},
                         {"input": json.dumps(views["C"])}):
            with self.assertRaisesRegex(ValueError, "outside protocol"):
                reader.validate_requests(dict(bodies, E=dict(bodies["E"], **mutation)), self.world, self.trace)

    def test_fixed_ceiling_and_separate_inference_budget(self):
        row = trial.run(self.spec, self.trace)
        fixed = row["fixed"]
        self.assertTrue(all(fixed["readings"][k]["score"]["goal_ok"] for k in "BCDE"))
        self.assertEqual([fixed["readings"][k]["response"]["inferences"] for k in "BCDE"], [2, 0, 0, 1])
        self.assertTrue(fixed["limited"]["0"]["C"]["score"]["goal_ok"])
        self.assertFalse(fixed["limited"]["0"]["E"]["score"]["goal_ok"])
        self.assertTrue(fixed["limited"]["1"]["E"]["score"]["goal_ok"])
        self.assertTrue(fixed["readings"]["one"]["score"]["protocol_ok"])
        self.assertFalse(fixed["readings"]["one"]["score"]["goal_ok"])
        baseline = metrics.summarize([row])
        candidate = dict(deepcopy(baseline), source_bytes=50, excluded=[])
        result = {"summary": {"base": baseline, "example": candidate}}
        self.assertEqual(decision.screen(result)["best"], "example")
        for panel in ("fixed", "own"):
            for key in ("stale", "recovery_stale"):
                candidate[panel][key] = 1
                self.assertEqual(decision.screen(result)["best"], "base")
                candidate[panel][key] = 0
        fixed["readings"]["C"]["score"]["goal_ok"] = False
        with self.assertRaisesRegex(ValueError, "score drift"):
            trial.audit_result(self.world, self.spec, row, self.trace)

    def test_worker_stops_mutation_and_limit_overrun(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "example.py"
            for operation in ("history.append({})", "public.candidates(question['inputs'][0], history)"):
                path.write_text("import public\nclass Mechanism(public.Mechanism):\n"
                                "    def read(self, question, history, rules, *, budget=None):\n"
                                f"        {operation}\n        return {{}}\n", encoding="utf-8")
                with Participant(path) as actor, self.assertRaisesRegex(ValueError, "worker failed"):
                    actor.session()("read", question=self.world["questions"]["base"], history=[], rules=[], budget=0)

    def test_forecast_precedes_calibration_and_common_prefix(self):
        with tempfile.TemporaryDirectory() as work:
            row = organization.experiment(Path(work), self.spec)
            row["control"] = organization.forecast_control(Path(work), self.spec)
            organization.validate(self.spec, row)
            results = organization.summary([row])["control"]
            self.assertEqual(results["normal"], results["normal_calc"])
            self.assertEqual(results["copy_calc"]["accepted"], 2)
            self.assertLess(results["copy"]["accepted"], 2)

    def test_paired_worlds_and_budget(self):
        pairs = metrics.paired([1, 0, 1, 0], [1, 0, 0, 1])
        self.assertEqual((pairs["wins"], pairs["losses"], pairs["ties"]), (1, 1, 2))
        cost = budget.proposal()
        self.assertEqual(cost["reader"]["calls"], 36)
        self.assertEqual(cost["reader"]["input_tokens"], 589824)
        self.assertEqual(cost["reader"]["output_tokens"], 32400)
        self.assertGreater(cost["confirmation"]["power_300"], 0.80)
        self.assertEqual(cost["confirmation"]["zero_stale_n_for_one_percent"], 299)

    def test_composition_must_save_checks_without_lowering_quality(self):
        controls = dict(goals=dict(C=4, E=4, transfer=4, neighbor=4, recovery=4))
        discovery = dict(own=controls, fixed=deepcopy(controls), retained=4, changed=4, path=dict(checks=4))
        combo = deepcopy(discovery)
        self.assertFalse(decision.complementary(discovery, combo))
        combo["path"]["checks"] = 0
        self.assertTrue(decision.complementary(discovery, combo))
        for panel in ("own", "fixed"):
            for arm in controls["goals"]:
                worse = deepcopy(combo)
                worse[panel]["goals"][arm] -= 1
                self.assertFalse(decision.complementary(discovery, worse))
        for field in ("retained", "changed"):
            self.assertFalse(decision.complementary(discovery, {**combo, field: 3}))


class ReaderReservations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        small = patch.object(reader, "N", 2)
        small.start()
        cls.addClassCleanup(small.stop)
        scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.source = Path(scratch.name) / "snapshots"
        cls.pin = reader.prepare(cls.source, "test")

    def setUp(self):
        import shutil
        self.folder = self.source.parent / self._testMethodName
        shutil.copytree(self.source, self.folder)
        if not find_spec("httpx"):
            self.enterContext(patch.object(reader, "preflight"))

    def test_offline_resume_must_not_regenerate_committed_results(self):
        with patch.object(reader, "_send", side_effect=AssertionError("unexpected network")):
            self.assertEqual(reader.execute(self.folder, "run", stop_after=2)["completed"], 2)
            old = (self.folder / "offline/slot-00.json").read_bytes()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                reader.execute(self.folder, "audit")
            result = reader.execute(self.folder, "resume")
            self.assertEqual(result["api_calls"], 0)
            self.assertEqual(result["by_arm"]["changed"]["protocol_ok"], 2)
            self.assertEqual(reader.execute(self.folder, "audit"), result)
            self.assertEqual((self.folder / "offline/slot-00.json").read_bytes(), old)
            slot = self.folder / "offline/slot-01.json"
            bad = load(slot)
            bad["request"]["input"] = "{}"
            slot.unlink()
            save(slot, bad)
            with self.assertRaisesRegex(ValueError, "slot drift"):
                reader.execute(self.folder, "audit")

    def test_approval_and_budget_reservation_before_call(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "unused-fixture"}), patch.object(reader, "_send") as send:
            with self.assertRaisesRegex(ValueError, "approval"):
                reader.execute(self.folder, "run", live=True)
            send.assert_not_called()
            booking = self.folder / "live/slot-00.reserve"

            def interrupted(body):
                self.assertEqual(load(booking)["input_tokens"], budget.INPUT)
                raise InterruptedError

            send.side_effect = interrupted
            with self.assertRaises(InterruptedError):
                reader.execute(self.folder, "run", live=True, approval=self.pin)
            status = reader.status(self.folder, True)
            self.assertEqual(len(status["uncertain"]), 1)
            self.assertEqual(len(status["pending"]), 5)
            with self.assertRaisesRegex(ValueError, "unknown charge"):
                reader.execute(self.folder, "resume", live=True, approval=self.pin)
            self.assertEqual(send.call_count, 1)
            self.assertNotIn("unused-fixture", booking.read_text(encoding="utf-8"))

    def test_synthetic_transport_failure_is_terminal(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "unused-fixture"}), patch.object(
                reader, "_send", return_value={"error": "unknown_charge"}) as send:
            for cmd in ("run", "resume"):
                with self.assertRaisesRegex(ValueError, "failed slot"):
                    reader.execute(self.folder, cmd, live=True, approval=self.pin)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(len(reader.status(self.folder, True)["failed"]), 1)

    @staticmethod
    def simulated(body):
        answer = reader._measure({"request": body}, False)["answer"]
        return dict(answer=answer, model=budget.MODEL, input_tokens=1000, output_tokens=80)

    @unittest.skipUnless(find_spec("httpx"), "optional pilot transport")
    def test_wire_and_parser_without_network(self):
        import httpx

        _, slots = reader.inspect(self.folder)
        body = slots[0]["request"]
        sample = self.simulated(body)
        response = dict(status="completed", model=budget.MODEL,
                        usage={"input_tokens": 1000, "output_tokens": 80},
                        output=[dict(type="message", content=[dict(type="output_text", text=encode(sample["answer"]))])])
        with patch.object(httpx, "post", return_value=httpx.Response(200, json=response)) as post, \
                patch.dict("os.environ", {"OPENAI_API_KEY": "unused-fixture"}), \
                patch("sys.stdin", io.StringIO(encode(body))), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(reader.preflight(slots)["checked"], 6)
            post.assert_not_called()
            reader._worker()
            self.assertEqual(json.loads(stdout.getvalue()), sample)
            self.assertEqual(post.call_count, 1)
            self.assertEqual(encode(post.call_args.kwargs["json"]), encode(body))
        with patch.object(httpx, "__version__", "different"), self.assertRaisesRegex(ValueError, "drift"):
            reader.preflight(slots)

    def test_mock_resume_charges_each_slot_once(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "unused-fixture"}), patch.object(
                reader, "_send", side_effect=self.simulated) as send:
            reader.execute(self.folder, "run", live=True, approval=self.pin, stop_after=3)
            self.assertEqual(reader.status(self.folder, True)["tokens"], [3000, 240])
            result = reader.execute(self.folder, "resume", live=True, approval=self.pin)
            self.assertEqual(reader.execute(self.folder, "audit", live=True), result)
            self.assertEqual(result["by_arm"]["changed"]["justified_refusal"], 2)
            self.assertEqual(send.call_count, 6)
            self.assertEqual(reader.status(self.folder, True)["tokens"], [6000, 480])

    def test_excess_usage_or_missing_response_is_terminal(self):
        reply = self.simulated(reader.inspect(self.folder)[1][0]["request"])
        reply["output_tokens"] = budget.OUTPUT + 1
        with patch.dict("os.environ", {"OPENAI_API_KEY": "unused-fixture"}), patch.object(
                reader, "_send", return_value=reply) as send:
            for command in ["run", "resume"]:
                with self.assertRaisesRegex(ValueError, "failed slot"):
                    reader.execute(self.folder, command, live=True, approval=self.pin)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(load(self.folder / "live/slot-00.json")["skip"], "missing_or_excess_usage")
            for bad in (None, {}, dict(reply, model="other")):
                send.return_value = bad
                self.assertEqual(reader._measure({"request": {}}, True)["error"], "unsafe_or_unknown_response")

    def test_drift_prevents_send(self):
        with patch.object(reader, "_send", side_effect=AssertionError("unexpected network")):
            with patch.object(reader, "INSTRUCTIONS", "drift"), self.assertRaisesRegex(ValueError, "drift"):
                reader.execute(self.folder, "run", live=True, approval=self.pin)
            path = self.folder / "snapshot-01.json.gz"
            snapshot = load(path)
            snapshot["requests"]["E"]["input"] = "leak"
            path.unlink()
            save(path, snapshot)
            with self.assertRaisesRegex(ValueError, "snapshot drift"):
                reader.execute(self.folder, "run", live=True, approval=self.pin)
