"""III. Контроллер, причинные удаления, перенос, кумулятивный счёт."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .memory import Memory
from .trajectory import _ideal, _positive_slots, _rebuild, run_step
from .trajectory_engine import digest
from .trajectory_metrics import group, history, payback, read_rows


def task(name, **changes):
    base = dict(id=name, family="plain", scope="x", version=1, domain="tariff",
                source=None, event="normal", values=[3, 5, 2])
    return {**base, **changes}


class Decisions(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_same_solver_uses_local_proof_after_restart(self):
        state = dict(bit=1, rate=2)
        for branch in ("GUARD", "INDEX", "RULES", "FULL"):
            with self.subTest(branch=branch), Memory(self.root / branch, branch) as m:
                first = run_step(m, task("a"), state)
                self.assertEqual((18, 2), (first["action"], first["judge"]["cost"]))
                m.restart()
                raw = task("b", values=[2, 5, 3])
                current = run_step(m, raw, dict(bit=1, rate=6))
                self.assertEqual(45, current["action"])
                self.assertEqual(2 if branch == "GUARD" else 1, current["judge"]["cost"])
                self.assertEqual(6, current["evidence"]["value"])
                if branch != "GUARD":
                    basis = current["proposal"]["basis"]
                    self.assertEqual("a", basis["metadata"]["id"])
                    self.assertFalse(m.valid(basis["key"], basis["revision"]))

    def test_late_revocation_hidden_from_first_probe(self):
        raw = task("a", event="revoke")
        state = dict(bit=0, rate=6)
        with Memory(self.root / "a", "GUARD") as m:
            blocked = run_step(m, raw, state)
            plain = run_step(m, task("a"), state)
        self.assertEqual(plain["input_hash"], blocked["input_hash"])
        self.assertEqual(plain["commitment"], blocked["commitment"])
        self.assertNotEqual(digest(history([plain])), digest(history([blocked])))
        self.assertTrue(blocked["permissions"]["probe"])
        self.assertFalse(blocked["permissions"]["action"])
        self.assertTrue(blocked["judge"]["prevented"])
        self.assertFalse(blocked["executed"])
        self.assertEqual(1, blocked["judge"]["cost"])
        self.assertEqual("revoke", raw["event"])

    def test_bad_release_cannot_destroy_unrelated_valid_knowledge(self):
        state = dict(bit=1, rate=1)
        with Memory(self.root / "current", "RULES") as m:
            run_step(m, task("a"), state)
            before = m.audit()
            with self.assertRaisesRegex(ValueError, "external revision"):
                run_step(m, task("b", event="reopen", version=2), state)
            with self.assertRaisesRegex(ValueError, "missing earlier ban"):
                run_step(m, task("c", event="blocked"), state)
            self.assertEqual(before, m.audit())

    def test_distinct_ablations_do_not_claim_success_for_extra_stops(self):
        state = dict(bit=1, rate=1)
        with Memory(self.root / "raw", "FULL", inference=False) as m:
            run_step(m, task("a"), state)
            self.assertIsNone(m.get("iii:rule:x"))
            t = task("b", values=[3, 5, 6])
            raw = run_step(m, t, state, policy="NO_STORE", frozen=True)
            no_infer = run_step(m, t, state, policy="NO_INFER", frozen=True)
            no_search = run_step(m, t, state, policy="NO_SEARCH", frozen=True)
            no_compute = run_step(m, t, state, policy="NO_COMPUTE", frozen=True)
        self.assertEqual(1, raw["judge"]["cost"])
        self.assertEqual(2, no_infer["judge"]["cost"])
        self.assertIsNotNone(no_infer["input"]["basis"])
        self.assertIsNone(no_search["input"]["basis"])
        self.assertFalse(no_compute["judge"]["solved"])
        self.assertTrue(no_compute["judge"]["extra_stop"])

    def test_false_claim_survives_eviction_but_never_becomes_a_fact(self):
        state = dict(bit=0, rate=5)
        with Memory(self.root / "full") as m:
            old = run_step(m, task("a"), state)
            claim = run_step(m, task("b", event="false"), state)
            self.assertEqual({"bit": 1, "certified": False}, claim["input"]["claim"])
            self.assertEqual(["iii:fact:x", "iii:rule:x"], claim["updates"]["invalidated"])
            self.assertFalse(m.valid("iii:rule:x", old["updates"]["rule"]))
            self.assertIsNone(claim["action"])
            m.restart()
            with patch(__package__+".trajectory_engine.observe_iii", side_effect=AssertionError):
                paused = run_step(m, task("c", event="blocked"), state)
            self.assertEqual([], paused["checks"])
            self.assertEqual(0, paused["judge"]["cost"])
            with self.assertRaisesRegex(ValueError, "external revision"):
                run_step(m, task("d", event="reopen"), state)
            restored = run_step(m, task("e", version=2, event="reopen"), dict(bit=1, rate=3))
            self.assertEqual(3, restored["judge"]["cost"])
            self.assertIsNone(restored["proposal"]["basis"])
            self.assertEqual(2, m.record("iii:rule:x")["metadata"]["version"])

    def test_removal_before_rebuild_and_no_feedback(self):
        state = dict(bit=1, rate=4)
        with Memory(self.root / "paid", "RULES") as m:
            prefix = history([run_step(m, task(str(i), scope=scope), state)
                              for i, scope in enumerate(("x", "y", "z"))])
        fresh = task("4")
        for branch, cost in (("DROP_FACT", 2), ("DROP_NOISE", 1), ("NO_REUSE", 1), ("IDEAL", 1)):
            with self.subTest(branch=branch), Memory(self.root / branch, batch_size=32) as m:
                _rebuild(m, prefix, branch)
                before = m.audit()
                row = run_step(m, fresh, state, policy=branch, ideal=_ideal(prefix, fresh), frozen=True)
                self.assertEqual(cost, row["judge"]["cost"])
                self.assertEqual(before, m.audit())
                self.assertEqual({}, row["updates"])
                if branch == "DROP_FACT":
                    self.assertIsNone(m.record("iii:rule:x"))
                if branch == "NO_REUSE":
                    self.assertEqual("fact", row["proposal"]["basis"]["kind"])

    def test_window_does_not_remove_an_older_ban(self):
        state = dict(bit=1, rate=3)
        with Memory(self.root / "paid", "RULES", batch_size=32) as m:
            rows = [run_step(m, task("a", event="conflict"), state)]
            rows.extend(run_step(m, task(str(i), scope="y"), state) for i in range(33))
        with Memory(self.root / "cut", batch_size=32) as m:
            _rebuild(m, history(rows), "LAST32")
            paused = run_step(m, task("z", event="blocked"), state)
            self.assertTrue(paused["judge"]["mandatory_stop"])
            self.assertTrue(m.record("iii:rule:y"))

    def test_equal_slot_removal_keeps_controls_and_original_charge(self):
        with Memory(self.root / "source", "RULES") as m:
            rows = [
                run_step(m, task("short", scope="x"), dict(bit=0, rate=1)),
                run_step(m, task("second", scope="y"), dict(bit=1, rate=2)),
                run_step(m, task("длинная запись", scope="z"), dict(bit=1, rate=3)),
                run_step(m, task("ban", scope="b", event="false"), dict(bit=1, rate=4)),
            ]
        prefix = history(rows)
        original = digest(prefix)
        raw_sizes = set()
        for policy, step, retained in (("DROP_FACT", 1, "z"), ("DROP_NOISE", 3, "x")):
            slots, stats = _positive_slots(prefix, policy)
            self.assertEqual({1, 2, 3} - {step}, set(slots))
            self.assertEqual({1024}, {len(s) for s in slots.values()})
            self.assertEqual((3072, 1024, 2048), (stats["source_bytes"], stats["removed_bytes"],
                                                 stats["retained_bytes"]))
            raw_sizes.add(stats["removed_payload_bytes"])
            with Memory(self.root / policy, batch_size=32) as m:
                self.assertEqual(stats, _rebuild(m, prefix, policy))
                m.restart()
                self.assertIsNotNone(m.record("iii:ban:b"))
                self.assertIsNotNone(m.record("iii:rule:" + retained))
                self.assertIsNone(m.record("iii:fact:" + prefix[step-1]["task"]["scope"]))
        self.assertEqual(2, len(raw_sizes))
        self.assertEqual(original, digest(prefix))
        self.assertEqual(5, sum(c["cost"] for r in prefix for c in r["checks"]))
        prefix[2]["task"]["id"] = "я" * 512
        with Memory(self.root / "overflow", "INDEX") as m:
            with self.assertRaisesRegex(ValueError, "slot overflow"):
                _rebuild(m, prefix, "DROP_NOISE")
            self.assertEqual([], m.keys())

    def test_local_exception_and_zero_are_not_a_transfer_success(self):
        with Memory(self.root / "t", batch_size=32) as m:
            run_step(m, task("source"), dict(bit=1, rate=8))
            target = task("target", source="x", scope="kit", domain="kit")
            local = dict(bit=0, rate=9)
            exception = run_step(m, target, local)
            self.assertEqual("transfer", exception["proposal"]["origin"])
            self.assertEqual([0, 9], [c["observation"]["value"] for c in exception["checks"]])
            self.assertEqual(0, exception["action"])
            self.assertTrue(exception["judge"]["solved"])
            self.assertEqual(0, m.get("iii:rule:kit"))
            again = run_step(m, dict(target, id="next"), local)
            self.assertEqual("local", again["proposal"]["origin"])
            self.assertEqual(1, again["judge"]["cost"])

    def test_capped_and_bundled_operations_use_transformed_values(self):
        with Memory(self.root / "f", "INDEX") as m:
            t = task("t", family="capped", values=[12, 9, 2])
            a = run_step(m, t, dict(bit=0, rate=2))
            self.assertEqual((32, 0), (a["action"], a["evidence"]["probe"]))
            t = task("k", family="bundled", scope="z", domain="kit", values=[10, 1, 5])
            b = run_step(m, t, dict(bit=1, rate=4))
            self.assertEqual((8, 1), (b["action"], b["evidence"]["probe"]))

    def test_changed_log_duplicates_and_costs_are_rejected(self):
        import gzip

        with Memory(self.root / "guard", "GUARD") as m:
            item = run_step(m, task("id"), dict(bit=0, rate=1))
        row = dict(project="p", series="own", branch="GUARD", task="id", step=1, **item)
        descriptor = dict(project="p", assignments=2, decisions=digest("wrong"))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            group([row, row], descriptor)
        with self.assertRaisesRegex(ValueError, "wrong row count"):
            group([row], descriptor)
        row["judge"]["cost"] += 1
        with self.assertRaisesRegex(ValueError, "charge"):
            group([row, row], descriptor)
        (self.root / "trajectory.json").write_text(json.dumps(descriptor), encoding="utf-8")
        (self.root / "decisions.jsonl.gz").write_bytes(gzip.compress(b"{}\n"))
        with self.assertRaisesRegex(ValueError, "damaged log"):
            read_rows(self.root)

    def test_payback_is_cumulative_strict_and_quality_gated(self):
        def row(cost, solved=True, error=False):
            return {"judge": dict(cost=cost, solved=solved, error=error)}

        base = [row(2), row(1), row(2), row(1, False)]
        series = [row(1), row(2), row(1, False), row(1)]
        p = payback(series, base)
        self.assertEqual((1, 4, 1, False), (p["first"], p["sustained"], p["tail"], p["last32"]))
        self.assertEqual(dict(n=2, full=3, base=3), p["mutual"])
        series[2] = row(1, False, True)
        self.assertIsNone(payback(series, base)["sustained"])
        self.assertIsNone(payback(base, base)["first"])
        self.assertTrue(payback([row(1)]*32, [row(2)]*32)["last32"])
