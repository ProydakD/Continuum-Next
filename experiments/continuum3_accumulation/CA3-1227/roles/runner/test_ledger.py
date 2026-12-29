"""Технические unit/SQLite-проверки. Все данные вымышлены. Внешние сессии не запускаются."""

import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ledger import EMPTY, EMPTY_BYTES, INPUTS, MODEL, Ledger, check_inputs

WORK = Path(__file__).resolve().parents[2] / "work" / "runner"
VOID = (EMPTY_BYTES, EMPTY_BYTES)
PROFILE = (b'["synthetic write"]', b'{"db":"frozen","index":"1"}')
JUDGMENT = {"status": "judged", "success": 1, "critical": 0}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(obj):
    return sha(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def case(arm, t=10, slot=0, position=1, parent=None, project="test", **changes):
    attrs = dict(project=project, step=t, slot=slot, stratum="reuse", wave=t + slot + 26,
                 position=position, arm=arm, role="probe" if slot else "rebuild" if arm == "D10" else "main",
                 task=digest([project, t, slot]), snapshot=digest([project, t if slot else t - 1]),
                 judge=digest(["synthetic-check", project, t, slot]), freeze=digest("unit"), parent=parent)
    attrs.update(changes)
    return dict(attrs, id=digest(attrs))


def issue(p, start=1, **overrides):
    return {k: p[k] for k in INPUTS} | dict(session=p["id"][:24], started_ms=start) | overrides


def finish(ledger, p, end, profile=VOID):
    rid = p["id"]
    ledger.save(rid, {"assignment": rid, "synthetic": True}, *profile)
    ledger.judge(rid, JUDGMENT)
    return ledger.seal(rid, {"ended_ms": end, "missing_reason": "synthetic"})


class TestLedger(unittest.TestCase):
    def setUp(self):
        WORK.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=WORK, prefix="unit-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db = self.root / "unit.sqlite"
        self.p = case("B")
        self.rid = self.p["id"]

    def test_exact_dev_prefix_order_and_barrier(self):
        a = case("A", position=2)
        b = case("B", 11, parent=self.rid)
        with Ledger(self.db, [self.p, a, b]) as log:
            self.assertEqual(len(log.pending()), 3)
            self.assertFalse(log.results())
            with self.assertRaisesRegex(ValueError, "order"):
                log.issue(a["id"], issue(a))
            log.issue(self.rid, issue(self.p, start=2))
            with self.assertRaisesRegex(ValueError, "start order"):
                log.issue(a["id"], issue(a, start=1))
            log.issue(a["id"], issue(a, start=2))
            finish(log, a, end=20)
            with self.assertRaisesRegex(ValueError, "barrier"):
                log.issue(b["id"], issue(b, start=21))
            finish(log, self.p, end=7, profile=PROFILE)
            with self.assertRaisesRegex(ValueError, "barrier"):
                log.issue(b["id"], issue(b, start=19), *PROFILE)
            with self.assertRaisesRegex(ValueError, "source snapshot"):
                log.issue(b["id"], issue(b, start=20), PROFILE[0], b"wrong index")
            with self.assertRaisesRegex(ValueError, "source snapshot"):
                log.issue(b["id"], issue(b, start=20), b"wrong logical", PROFILE[1])
            log.issue(b["id"], issue(b, start=20), *PROFILE)
            self.assertEqual([r["id"] for r in log.results()], [self.rid, a["id"]])
            self.assertEqual(log.pending(), [{"id": b["id"], "state": "issued"}])
            self.assertEqual(log.verify()["events"], 12)

    def test_independent_project_barriers_and_sessions(self):
        a = case("D", 21, project="other", position=3)
        with Ledger(self.db, [self.p, a]) as log:
            log.issue(self.rid, issue(self.p, start=12))
            with self.assertRaisesRegex(ValueError, "session"):
                log.issue(a["id"], issue(a, session=issue(self.p)["session"]))
            log.issue(a["id"], issue(a, start=1))
            finish(log, a, 3)
            self.assertEqual(log.state(self.rid), "issued")

    def test_plan_rejects_reidentified_foreign_branch_or_case(self):
        d = case("D", position=2)
        for invalid in (
            [self.p, case("C", position=2, task=digest("wrong task"))],
            [self.p, case("B", 11)],
            [self.p, d, case("D", 11, parent=self.rid)],
            [self.p, d, case("D10", slot=1, parent=self.rid)],
            [self.p, case("D0", slot=1, parent=self.rid)],
            [self.p, case("B", slot=1, parent=self.rid), case("B", 11, parent=self.rid, snapshot=digest("wrong"))],
            [case("D10", 15)],
            [case("D10", 16), case("D10", 41, parent=case("D10", 16)["id"])],
            [self.p, case("A", position=2, freeze=digest("different"))],
            [self.p, self.p],
            [dict(self.p, wave=1)],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                Ledger(self.db, invalid)
        self.assertFalse(self.db.exists())

    def test_control_snapshots(self):
        d = case("D")
        p = case("D10", slot=1, parent=d["id"])
        q = case("D0", slot=1, position=2)
        with Ledger(self.db, [d, p, q]) as log:
            log.issue(d["id"], issue(d))
            finish(log, d, end=10, profile=PROFILE)
            with self.assertRaisesRegex(ValueError, "source"):
                log.issue(p["id"], issue(p, start=11))
            log.issue(p["id"], issue(p, start=11), *PROFILE)
            with self.assertRaisesRegex(ValueError, "source"):
                log.issue(q["id"], issue(q, start=11), *PROFILE)
            log.issue(q["id"], issue(q, start=11))
            for bad in ((PROFILE[0], b"changed index"), (b"changed memory", PROFILE[1])):
                with self.assertRaisesRegex(ValueError, "write"):
                    log.save(p["id"], {"synthetic": True}, *bad)
            finish(log, p, 16, PROFILE)
            finish(log, q, 14)
            self.assertEqual(log.record(q["id"])["physical_after"], EMPTY)
            self.assertEqual(log.verify()["snapshots"], 3)

    def test_a_never_writes(self):
        a = case("A", t=33, position=4)
        with Ledger(self.db, [a]) as log:
            log.issue(a["id"], issue(a))
            with self.assertRaisesRegex(ValueError, "write"):
                log.save(a["id"], {"synthetic": True}, *PROFILE)
            self.assertEqual(log.state(a["id"]), "issued")

    def test_recovery_explicit_loss_only_and_unknown_charges(self):
        with Ledger(self.db, [self.p]) as log:
            with self.assertRaises(ValueError):
                log.lose(self.rid, 3, "not issued")
            log.issue(self.rid, issue(self.p))
            anchor = log.anchor()
        with Ledger(self.db, [self.p], anchor=anchor) as log:
            with self.assertRaisesRegex(ValueError, "forbidden"):
                log.issue(self.rid, issue(self.p))
            with self.assertRaisesRegex(ValueError, "time"):
                log.lose(self.rid, 1, "ambiguous")
            self.assertEqual(log.anchor(), anchor)
            result = log.lose(self.rid, 12, "receipt missing")
            self.assertIsNone(result["cost_microusd"])
            self.assertEqual(result["status"], "lost")
            self.assertEqual(log.verify(anchor)["lost"], 1)
            with self.assertRaisesRegex(ValueError, "loss"):
                log.lose(self.rid, 15, "retry")

    def test_provenance_copy_and_matching_primary(self):
        with Ledger(self.db, [self.p]) as log:
            source = issue(self.p, opaque=["факт"])
            log.issue(self.rid, source)
            source["opaque"][0] = "changed"
            row = finish(log, self.p, 5, PROFILE)
            record = log.record(self.rid)
            self.assertEqual(record["issue"]["opaque"], ["факт"])
            self.assertEqual(log.snapshot(record["physical_after"]), PROFILE[1])
            self.assertEqual(log.snapshot(record["after"]), PROFILE[0])
            self.assertEqual(digest(log.primary(self.rid)), row["receipt"])
            row["success"] = 0
            record["issue"]["opaque"].clear()
            self.assertEqual(log.results()[0]["success"], 1)
            self.assertEqual(log.primary(self.rid)["issue"]["opaque"], ["факт"])
            with self.assertRaisesRegex(ValueError, "forbidden"):
                log.issue(self.rid, issue(self.p))

    def test_bound_primary_and_external_results(self):
        a = case("A", position=2)
        with Ledger(self.db, [self.p, a]) as log:
            log.issue(self.rid, issue(self.p))
            for bad in (dict(session="another"), dict(stage="synthetic"),
                        dict(observed_model="another"), dict(observed_effort="another")):
                with self.assertRaises(ValueError):
                    log.save(self.rid, bad, *VOID)
            row = finish(log, self.p, end=3)
            log.verify_results([row])  # Следующий ID не выдан, строки для него быть не должно.
            for rows in ([], [row, row], [dict(row, id=a["id"])],
                         [dict(row, success=True)], [dict(row, receipt=sha(b"wrong"))]):
                with self.assertRaises(ValueError):
                    log.verify_results(rows)
            log.issue(a["id"], issue(a, start=2))
            second = finish(log, a, end=4)
            log.verify_results([second, row])

    def test_bad_primary_time_counters_and_configuration(self):
        with Ledger(self.db, [self.p]) as log:
            for bad in (dict(task=digest("wrong")), dict(snapshot=digest("wrong")), dict(judge=digest("wrong")),
                        dict(started_ms=True), dict(started_ms=-1), dict(model="other"), dict(effort="other")):
                with self.assertRaises(ValueError):
                    log.issue(self.rid, issue(self.p, **bad))
            log.issue(self.rid, issue(self.p))
            with self.assertRaisesRegex(ValueError, "foreign"):
                log.save(self.rid, {"assignment": digest("foreign")}, *PROFILE)
            log.save(self.rid, {"attempt": 1}, *PROFILE)
            with self.assertRaisesRegex(ValueError, "loss"):
                log.lose(self.rid, 5, "receipt present")
            for bad in (dict(success=True), dict(status="refused"), dict(critical=1)):
                with self.assertRaises(ValueError):
                    log.judge(self.rid, JUDGMENT | bad)
            log.judge(self.rid, JUDGMENT)
            for bad in (dict(ended_ms=1), dict(input_tokens=-1), dict(cached_input=10, input_tokens=2),
                        dict(memory_microusd=1, cost_microusd=0), dict(output_tokens=0.1), dict(missing_reason=" "),
                        dict(confirmed=True), dict(confirmed=False), dict(observed_model="other")):
                with self.assertRaises(ValueError):
                    log.seal(self.rid, dict(ended_ms=2, missing_reason="synthetic") | bad)
            result = log.seal(self.rid, dict(ended_ms=2, missing_reason="synthetic", confirmed=True,
                                           observed_model=MODEL, observed_effort="xhigh",
                                           configuration_evidence="fictional unit fixture only"))
            self.assertTrue(result["confirmed"])

    def test_closed_profile_includes_index_and_wal(self):
        profile = self.root / "profile"
        profile.mkdir()
        (profile / "index").mkdir()
        (profile / "index" / "1.bin").write_bytes(b"first")
        (profile / "state-wal").write_bytes(b"wal")
        with Ledger(self.db, [self.p]) as log:
            log.issue(self.rid, issue(self.p))
            finish(log, self.p, 3, (PROFILE[0], profile))
            manifest = log.snapshot(log.record(self.rid)["physical_after"])
            self.assertIn(b"index/1.bin", manifest)
            self.assertIn(b"state-wal", manifest)
            self.assertIn(sha(b"first").encode(), manifest)

    def test_check_actual_inputs(self):
        raw = dict(task=b"synthetic prompt", snapshot=b"frozen S(t)", judge=b"synthetic fixture")
        hashes = {k: sha(v) for k, v in raw.items()}
        self.assertEqual(check_inputs(hashes, **raw), hashes)
        with self.assertRaises(ValueError):
            check_inputs(hashes, **(raw | dict(snapshot=b"future S(t+1)")))

    def test_wrong_resume_plan_missing_database_and_truncated_anchor(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            Ledger(self.db, [self.p], resume=True)
        with Ledger(self.db, [self.p]) as log:
            anchor = log.anchor()
            with self.assertRaises(sqlite3.OperationalError):
                Ledger(self.db, [self.p])
        with self.assertRaises(ValueError):
            Ledger(self.db, [case("C")])
        with self.assertRaisesRegex(ValueError, "truncated"):
            Ledger(self.db, [self.p], anchor=anchor | dict(events=2))
        with self.assertRaisesRegex(ValueError, "prefix"):
            Ledger(self.db, [self.p], anchor=anchor | dict(head=digest("wrong")))

    def test_corruption_after_clean_close_is_detected(self):
        for index, sql in enumerate((
            "UPDATE events SET body='{}' WHERE state='issued'",
            "UPDATE snapshots SET content=x'1234'",
            "DELETE FROM snapshots",
            "DELETE FROM events WHERE state='sealed'",
            "UPDATE tip SET sha='wrong'",
        )):
            with self.subTest(sql=sql):
                path = self.root / f"corrupt-{index}.sqlite"
                with Ledger(path, [self.p]) as log:
                    log.issue(self.rid, issue(self.p))
                    finish(log, self.p, 5, PROFILE)
                db = sqlite3.connect(path)
                try:
                    with db:
                        db.execute(sql)
                finally:
                    db.close()
                with self.assertRaises(ValueError):
                    Ledger(path, [self.p], resume=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
