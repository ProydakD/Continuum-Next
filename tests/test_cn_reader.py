"""Локальная проверка учёта. Никаких внешних чтений или платных повторов."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from experiments import cn_reader as reader


class ReaderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "reservations"
        reader.init(self.root)
        env = patch.dict(os.environ, CN_READER_RUN=str(self.root))
        env.start()
        self.addCleanup(env.stop)

    def test_receipt_counts_all_generated_tokens(self):
        result = reader._decode(dict(model=reader.MODEL, status="completed", reasoning={"effort": reader.EFFORT},
                                     output=[{"type": "message", "content": [{"type": "output_text", "text": "OK"}]}],
                                     usage=dict(input_tokens=42, output_tokens=300, output_tokens_details={
                                         "reasoning_tokens": 270})))
        self.assertAlmostEqual(result["usd"], (42 * .1 + 300 * .5) / 1e6)
        self.assertEqual(result["tokens_out"], 300)
        self.assertEqual(result["text"], "OK")

    @unittest.skipUnless(importlib.util.find_spec("dotenv"), "pilot extra")
    def test_resume_never_reissues_and_rejects_configuration_drift(self):
        result = dict(text="ok", status="ok", tokens_in=1, tokens_out=1, usd=0.000001)
        with patch("dotenv.dotenv_values", return_value={"OPENAI_API_KEY": "unused"}), patch.object(
                reader, "_send", return_value=result) as send:
            first = reader.read("input", "test1")
            self.assertEqual(first, reader.read("input", "test1"))
            with self.assertRaises(ValueError):
                reader.read("altered", "test1")
            with patch.object(reader, "EFFORT", "high"), self.assertRaises(ValueError):
                reader.read("input", "test1")
            self.assertEqual(send.call_count, 1)
        self.assertEqual(reader.audit(self.root)["calls"], 1)

    @unittest.skipUnless(importlib.util.find_spec("dotenv"), "pilot extra")
    def test_missing_receipt_blocks_even_another_assignment(self):
        with patch("dotenv.dotenv_values", return_value={"OPENAI_API_KEY": "unused"}), patch.object(
                reader, "_send", side_effect=OSError()) as send:
            with self.assertRaises(OSError):
                reader.read("input", "one")
            with self.assertRaisesRegex(RuntimeError, "unresolved"):
                reader.read("new", "two")
            self.assertEqual(send.call_count, 1)
        self.assertEqual(len(reader.audit(self.root)["unresolved"]), 1)
