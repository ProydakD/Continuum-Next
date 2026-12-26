"""Автономные проверки Transfer6. Нет зависимостей от сетевого SDK."""

import json
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.continuum3_v6.transport import digest, encode, sha256
from experiments.continuum3_v6.transport.exercise import example, fixture, permit, receipt
from experiments.continuum3_v6.transport.ledger import Journal, reconcile
from experiments.continuum3_v6.transport.pricing import Tariff, forecast, reprice
from experiments.continuum3_v6.transport.queue import PROFILES, freeze, lines, parse_lines, verify


class DirectoryCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)


class FrozenQueue(DirectoryCase):
    def setUp(self):
        super().setUp()
        self.source = self.root / "source.jsonl"
        self.queue = self.root / "queue"
        self.rows = [example(*key) for key in PROFILES]
        self.source.write_bytes(lines(self.rows))

    def test_roundtrip_canonical_bytes_and_source_binding(self):
        built = freeze(self.queue, [self.source])
        manifest = json.loads((self.queue / "manifest.json").read_bytes())
        self.assertFalse(manifest["authorized"])
        self.assertEqual(4, manifest["assignments"])
        self.assertEqual(sha256(self.source.read_bytes()), manifest["sources"][0]["sha256"])
        self.assertEqual(built, verify(self.queue, built["manifest_sha256"], [self.source]))
        for name, part in manifest["parts"].items():
            raw = (self.queue / name).read_bytes()
            self.assertEqual(sha256(raw), part["queue_sha256"])
            row, = parse_lines(raw)
            self.assertEqual("owner_hold", row["state"])
            self.assertEqual(digest(self.rows[0]["visible"]), row["visible_sha256"])
            self.assertNotIn("visible", row)
            self.assertEqual(len(encode(self.rows[0]["visible"])), row["visible_bytes"])
        with self.assertRaises(FileExistsError):
            freeze(self.queue, [self.source])
        self.source.write_bytes(lines(list(reversed(self.rows))))
        with self.assertRaises(ValueError):
            verify(self.queue, built["manifest_sha256"], [self.source])

    def test_forged_hash_missing_and_duplicate_shards(self):
        built = freeze(self.queue, [self.source])
        with self.assertRaises(ValueError):
            verify(self.queue, "0" * 64)
        path = self.queue / "VI-decisions.jsonl"
        raw = path.read_bytes()
        for changed in (b"", raw + raw, (self.queue / "VI-astra.jsonl").read_bytes()):
            path.write_bytes(changed)
            with self.assertRaises(ValueError):
                verify(self.queue, built["manifest_sha256"])

    def test_fail_closed_before_freeze(self):
        a, b = self.rows[2:]
        for batch in [
                [a], [a, b, b], [a, dict(b, visible={"changed": True})],
                [a, dict(b, round=True)], [a, dict(b, repeat=-1)],
                [a, dict(b, role="other")], [a, dict(b, model="other")],
                [a, dict(b, variants=["only"])], [a, dict(b, variants=["id", "id"])],
                [a, dict(b, mapping_sha256=digest(["other"]))],
        ]:
            with self.subTest(batch=batch), self.assertRaises(ValueError):
                self.source.write_bytes(lines(batch))
                freeze(self.queue, [self.source])
            self.assertFalse(self.queue.exists())
        for raw in [b'{"x":1,"x":1}\n', b'{"a":NaN}\n', b"{}\r\n", b"{}", b"\xef\xbb\xbf{}\n"]:
            with self.assertRaises(ValueError):
                parse_lines(raw)

    def test_empty_is_not_a_zero_cost_estimate(self):
        self.source.write_bytes(b"")
        self.assertEqual(0, freeze(self.queue, [self.source])["assignments"])
        estimate = forecast([])
        self.assertIsNone(estimate["invoice_usd"])
        self.assertIsNone(estimate["scenarios"]["high"]["bytes_per_round"])


class LocalJournal(DirectoryCase):
    def setUp(self):
        super().setUp()
        self.row = fixture()
        self.aid = self.row["assignment_id"]
        self.job = Journal.create(self.root / "journal.db", [self.row])
        self.grant = permit([self.row])

    def start(self):
        self.assertEqual("intent", self.job.intent(self.aid))
        self.assertEqual("mock_started", self.job.start(self.row, self.grant))

    def test_prestart_backup_cannot_issue(self):
        self.job.intent(self.aid)
        copy = self.job.backup(self.root / "copy.db")
        self.assertEqual("held", Journal(copy.path).start(self.row, self.grant))
        self.assertEqual(0, copy.report()["mock_starts"])
        self.assertEqual("mock_started", self.job.start(self.row, self.grant))

    def test_loss_of_sibling_or_start_record_latches_hold(self):
        second = fixture("second")
        rows = [self.row, second]
        grant = permit(rows)
        for change, expected in [
                ("DELETE FROM jobs WHERE state='received'", "queue_mismatch"),
                ("DELETE FROM events WHERE result='mock_started'", "ledger_mismatch")]:
            with self.subTest(expected=expected):
                job = Journal.create(self.root / f"{expected}.db", rows)
                job.intent(self.aid)
                self.assertEqual("mock_started", job.start(self.row, grant))
                answer = receipt(job, self.row)
                job.receive(self.aid, answer)
                job.record_charge(self.aid, answer["response_id"], "stub")
                with closing(sqlite3.connect(job.path)) as db, db:
                    db.execute(change)
                job.intent(second["assignment_id"])
                self.assertEqual(expected, job.start(second, grant))
                self.assertEqual("held", Journal(job.path).start(second, grant))

    def test_paid_does_not_imply_score_or_renew_permission(self):
        self.assertEqual("not_intended", self.job.start(self.row, self.grant))
        self.start()
        response = receipt(self.job, self.row)
        self.assertEqual("received", self.job.receive(self.aid, response))
        self.assertEqual("mock_charge", self.job.record_charge(self.aid, response["response_id"], "stub"))
        self.assertIsNone(self.job.report()["jobs"][0]["score"])
        self.assertEqual("not_intended", Journal(self.job.path).start(self.row, self.grant))
        self.assertEqual("scored", self.job.record_score(self.aid, response["response_id"], False))
        self.assertEqual("score_rejected", self.job.record_score(self.aid, response["response_id"], True))
        report = self.job.report()
        self.assertEqual(0, report["jobs"][0]["score"])
        self.assertEqual(1, report["mock_starts"])
        reconcile({self.aid}, [report])
        report["jobs"][0]["mock_receipt"]["body"] = "B"
        with self.assertRaisesRegex(ValueError, "unbound receipt"):
            reconcile({self.aid}, [report])

    def test_damaged_receipt_not_replayed_or_charged(self):
        self.start()
        response = receipt(self.job, self.row)
        self.job.receive(self.aid, response)
        with closing(sqlite3.connect(self.job.path)) as db, db:
            db.execute("UPDATE jobs SET receipt=?", (encode({**response, "body": "B"}),))
        self.assertIsNone(self.job.replay(self.row))
        self.assertEqual("score_rejected", self.job.record_score(self.aid, response["response_id"], True))
        self.assertEqual("charge_rejected", self.job.record_charge(self.aid, response["response_id"], "stub"))
        with self.assertRaises(ValueError):
            reconcile({self.aid}, [self.job.report()])

    def test_no_refill_missing_or_cancelled_in_flight(self):
        self.start()
        self.assertEqual("cancel_after_start", self.job.cancel(self.aid))
        self.assertIsNone(self.job.replay(self.row))
        response = receipt(self.job, self.row)
        self.assertEqual("late", self.job.receive(self.aid, response))
        self.assertEqual(response, Journal(self.job.path).replay(self.row))
        self.assertEqual("held", self.job.start(self.row, self.grant))
        self.assertEqual(1, self.job.report()["mock_starts"])


class Pricing(unittest.TestCase):
    def test_one_hot_units_and_cache_subset(self):
        # Единичные базисные коэффициенты, не тарифы провайдера.
        profile = fixture()["profile"]
        zero = Tariff("local-double", "stub", date(2000, 1, 1), "unit-test",
                      *[Decimal(0)] * 4)
        usage = {"input": 11, "cached": 3, "output": 5}
        for field, coefficient in (("normal", "0.000008"), ("cached", "0.000003"),
                                   ("output", "0.000005"), ("per_call", "1")):
            rate = replace(zero, **{field: Decimal(1)})
            self.assertEqual(Decimal(coefficient), reprice(profile, usage, rate))
        for bad in [dict(usage, cached=12), dict(usage, output=True), {}, dict(usage, input=-1)]:
            with self.assertRaises(ValueError):
                reprice(profile, bad, zero)
        for bad in [replace(zero, revision=""), replace(zero, provider="other"),
                    replace(zero, model="other"), replace(zero, output=Decimal("NaN"))]:
            with self.assertRaises(ValueError):
                reprice(profile, usage, bad)


if __name__ == "__main__":
    unittest.main()
