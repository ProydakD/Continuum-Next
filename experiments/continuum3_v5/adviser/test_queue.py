"""Отдельный журнал советника; тесты никогда не вызывают HTTP."""

import sqlite3
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from .__main__ import main, parser
from .protocol import canonical, digest, parse
from .queue import Queue, price
from .series import Study, requests, run
from .test_adviser import wire, world


class JournalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "offline.db"
        self.q = Queue(self.db, create=True)
        self.addCleanup(self.q.db.close)
        self.config = Study("IV", "dev", "standalone")
        self.provider = "decisions"
        self.entries = list(requests(self.config, [world()], None, self.provider, Counter()))
        self.plan = self.q.prepare(dict(provider=self.provider), self.entries)["plan_sha256"]
        self.sent = []

    def send(self, payload):
        ticket, = [t for _, t in self.entries if t["body"] == parse(payload)]
        self.assertEqual(ticket["body_sha256"], digest(parse(payload)))
        self.sent.append(payload)
        return 200, {"x-request-id": "artificial"}, canonical(dict(wire(ticket), id=f"synth_{len(self.sent)}"))

    def test_prepare_no_sender_before_plan_matches(self):
        for provider, plan in (("astra", self.plan), (self.provider, "outdated")):
            with self.assertRaisesRegex(ValueError, "plan_mismatch"):
                self.q.drain(provider, plan, self.send)
        self.assertFalse(self.sent)
        self.assertEqual(2, self.q.recount()["states"]["prepared"])
        with self.assertRaises(FileExistsError):
            Queue(self.db, create=True)
        with self.q.db:
            self.q.db.execute("UPDATE plans SET ticket='{}'")
        with self.assertRaisesRegex(ValueError, "changed_request"):
            self.q.drain(self.provider, self.plan, self.send)
        self.assertFalse(self.sent)

    def test_loss_before_saving_unknown_never_resent(self):
        def interrupt(payload):
            self.send(payload)
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.q.drain(self.provider, self.plan, interrupt)
        with Queue(self.db, write=True) as restarted:
            restarted.drain(self.provider, self.plan, self.send)
            recount = restarted.recount()
            self.assertEqual({"sending": 1, "terminal": 1}, recount["states"])
            self.assertEqual(1, recount["unknown_costs"])
            self.assertIsNone(recount["estimated_usd"])
            self.assertEqual(2, len(set(self.sent)))

    def test_network_loss_and_explicit_rejection(self):
        def lost(payload):
            self.send(payload)
            raise ConnectionResetError("unobserved")

        self.q.drain(self.provider, self.plan, lost)
        self.assertEqual(2, self.q.recount()["reasons"]["delivery_unknown"])
        dispatch = self.q.db.execute("SELECT id FROM dispatch LIMIT 1").fetchone()[0]
        with self.assertRaisesRegex(ValueError, "retry_not_allowed"):
            self.q.retry(dispatch)
        self.q.drain(self.provider, self.plan, self.send)
        self.assertEqual(2, len(self.sent))

    def test_explicit_retry_preserves_rejection(self):
        def rejected(payload):
            return 401, {}, '{"error":{"code":"denied","message":"not-to-be-saved"}}'

        self.q.drain(self.provider, self.plan, rejected)
        row = self.q.db.execute("SELECT id,result FROM dispatch WHERE state='terminal'").fetchone()
        self.assertIsNotNone(row)
        self.assertNotIn("not-to-be-saved", row["result"])
        self.assertIn("denied", row["result"])
        self.q.retry(row["id"])
        self.q.drain(self.provider, self.plan, self.send)
        recount = self.q.recount()
        self.assertEqual(3, recount["attempts"])
        self.assertEqual(2, recount["assignments"])
        self.assertEqual({"ok": 2, "http_401": 1}, recount["reasons"])
        self.assertEqual(2, recount["unique_provider_ids"])

    def test_not_before_provider_retry_after(self):
        self.q.drain(self.provider, self.plan, lambda _: (429, {"retry-after": "120"}, "{}"))
        row = self.q.db.execute("SELECT id FROM dispatch WHERE state='terminal'").fetchone()
        with self.assertRaisesRegex(ValueError, "retry_not_allowed"):
            self.q.retry(row["id"])
        with self.assertRaisesRegex(ValueError, "provider_retry_after"):
            self.q.drain(self.provider, self.plan, self.send)

    def test_competing_consumer_restart_and_offline_recount(self):
        def nested(payload):
            with Queue(self.db, write=True) as competitor:
                competitor.drain(self.provider, self.plan, self.send)
            return self.send(payload)

        self.q.drain(self.provider, self.plan, nested)
        self.q.drain(self.provider, self.plan, self.send)
        self.assertEqual(2, len(set(self.sent)))
        self.assertEqual(2, len(self.sent))
        with Queue(self.db) as replay:
            with self.assertRaises(sqlite3.OperationalError):
                replay.db.execute("DELETE FROM dispatch")
            report = replay.recount()
            self.assertEqual(2, report["format_valid"])
            self.assertEqual(2, report["unique_provider_ids"])
            self.assertEqual(200, report["usage"]["input_tokens"])
            self.assertEqual(40, report["usage"]["output_tokens"])
            with patch.object(Queue, "drain", side_effect=AssertionError("network")):
                score = run(self.config, [world()], provider=self.provider, mode="replay", receipt=replay.receipt)
            self.assertEqual(1, score["counts"]["valid"])
            self.assertEqual(1, score["order_changes"])
            wrong = run(Study("IV", "dev", "new"), [world()], provider=self.provider,
                        mode="replay", receipt=replay.receipt)
            self.assertEqual(1, wrong["reasons"]["missing_exact_receipt"])

    def test_rates_cache_unknown_reasoning_not_added_twice(self):
        usage = wire(self.entries[0][1])["usage"]
        usage["output_tokens_details"] = {"reasoning_tokens": 15}
        self.assertAlmostEqual((70 * .1 + 20 * .01 + 10 * .125) / 1e6,
                               price("decisions", usage, "standard", "2026-12-25"))
        self.assertAlmostEqual((70 * 8 + 20 * .4 + 10 * 10 + 20 * 40) / 1e6,
                               price("astra", usage, "standard", "2026-12-25"))
        self.assertIsNone(price("astra", usage, "unknown", "2026-12-25"))
        self.assertIsNone(price("astra", usage, "standard", "other-day"))
        del usage["input_tokens_details"]["cache_write_tokens"]
        self.assertIsNone(price("astra", usage, "standard", "2026-12-25"))

    def test_off_does_not_open_db(self):
        source = self.db.with_suffix(".jsonl")
        source.write_text(canonical(world()) + "\n", encoding="utf-8")
        args = parser().parse_args(["run", "--study", "IV", "--worlds", str(source), "--split", "dev",
                                    "--series", "example", "--db", str(self.db), "--adviser", "decisions"])
        with patch.object(Queue, "__init__", side_effect=AssertionError("disabled")):
            result = main(args)
        self.assertEqual("off", result["mode"])
        self.assertEqual({}, result["ledger"])
        self.assertEqual(2, self.q.recount()["states"]["prepared"])
