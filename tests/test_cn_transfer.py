"""Локальные проверки второго читателя. Нет обращения к API или данным оплаченных ответов."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from experiments import cn_transfer as transfer


class TransferTests(unittest.TestCase):
    def test_bad_writer_and_stale_packet_cannot_authorize(self):
        for case in transfer.SCENES:
            writer = dict(text=json.dumps(dict(property=transfer.SCENES[case][1], type="integer", minimum=0)))
            packet = transfer.bridge(case, writer)
            self.assertTrue(packet["picked"])
            self.assertEqual(packet["selected"], case == "copper")
            if case == "slate":
                self.assertNotIn("pixels", json.dumps(packet["packet"]))
            wrong = transfer.bridge(case, dict(text='{"minimum":false}'))
            self.assertFalse(wrong["selected"])
            self.assertFalse(transfer.correct_writer(case, dict(text=writer["text"].replace("0", "false"))))

    def test_prices_and_effort_are_not_inherited(self):
        response = dict(model=transfer.TERRA, status="completed", reasoning={"effort": "low"},
                        usage=dict(input_tokens=20, output_tokens=5, input_tokens_details=dict(cached_tokens=4)),
                        output=[dict(type="message", content=[dict(type="output_text", text="{}")])])
        measured = transfer.decode_usage(response, transfer.TERRA)
        self.assertAlmostEqual(measured["usd"], (16 + 4 * .05 + 5 * 5) / 1e6)
        with self.assertRaises(ValueError):
            transfer.decode_usage(response, transfer.LUNA)
        with self.assertRaises(ValueError):
            transfer.decode_usage(response | {"reasoning": {"effort": "high"}}, transfer.TERRA)

    def test_recount_rejects_missing_results_and_unknown_charges(self):
        with tempfile.TemporaryDirectory() as work, patch.object(transfer, "OUT", Path(work)), patch.object(
                transfer, "protocol", return_value={"schema": "test"}), patch.object(transfer, "send") as network:
            transfer.SAVE(transfer.OUT / "manifest.json", transfer.protocol())
            with self.assertRaisesRegex(ValueError, "missing job"):
                transfer.run()
            case, role, model = transfer.JOBS[0]
            transfer.SAVE(transfer.OUT / "00.request.json", dict(job=0, case=case, role=role,
                manifest=transfer.HASH(transfer.protocol()), record=transfer.HASH(None), at=0,
                payload=transfer.payload(model, transfer.prompt(case, role))))
            with self.assertRaisesRegex(RuntimeError, "unresolved"):
                transfer.run()
            network.assert_not_called()

    def test_history_does_not_read_the_current_target(self):
        for role in ("history", "reset"):
            view = transfer.prompt("raven", role).replace("shipment", "render")
            self.assertEqual(view, transfer.prompt("moss", role))
        for case in ("raven", "moss"):
            self.assertEqual(transfer.score(case, "reset", dict(text='{"probe":"rows"}'))["correct"],
                             case == "raven")
            self.assertFalse(transfer.score(case, "reset", dict(text="{}"))["correct"])
