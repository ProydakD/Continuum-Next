import tempfile
import unittest
from pathlib import Path

from continuum_next import ConflictError, IntegrityError, Store
from experiments.cn_ops import recovery, sync_trial
from experiments.cn_ops_check import _latency, _race
from experiments.cn_ops_scale import ROUNDS, graph, seed, storage, timings
from experiments.cn_ops_sync import Prefix, WORKSPACE, transfer


class Operations(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_latest_revision_must_not_reappear_on_a_deeper_page(self):
        s = Store(self.root / "pages.db", actor="writer")
        a = s.create_task("Alpha", "meter", "Read")["id"]
        b = s.create_task("Beta", "meter", "Read")["id"]
        s.create_task("Alpha", "meter", "Read", "other")
        s.claim_task(a, expected_revision=1)
        s.checkpoint_task(a, "Transfer", "Initial", expected_revision=2)
        first = s.bootstrap(limit=1, query="Meter", lease="available")
        self.assertEqual([r["id"] for r in first["tasks"]], [a])
        s.claim_task(b, expected_revision=1)
        s.finish_task(b, "future-only", expected_revision=2, entries=graph(1, 1))
        options = dict(source="meter/c0.0.ts", conditions="dev", version="v2", reason="new")
        preview = s.impact(**options)
        s.impact(**options, confirm=preview["digest"])
        tail = s.bootstrap(before_seq=first["before_seq"], at_seq=first["cursor"], query="meter",
                           lease="available", lease_at=first["lease_at"])
        self.assertEqual([(t["id"], t["revision"]) for t in tail["tasks"]], [(b, 1)])
        self.assertIsNone(tail["before_seq"])
        self.assertFalse(s.bootstrap(at_seq=first["cursor"], query="future-only", include_done=True)["tasks"])
        self.assertEqual([r["id"] for r in s.bootstrap()["tasks"]], [a])
        self.assertEqual(s.bootstrap(include_done=True, query="future-only")["tasks"][0]["revision"], 4)
        self.assertEqual(s.bootstrap(before_seq=1)["tasks"], [])

    def test_abrupt_exit_before_commit_and_missing_index(self):
        result = recovery(self.root)
        self.assertEqual(result["pre_commit_exit"], 73)
        self.assertEqual(result["before"]["anchor"], result["restored_anchor"])
        self.assertFalse(result["fallback"]["index_ready"])
        self.assertEqual(result["events_after_new_write"], 4)

    def test_scale_fixture_reproduces_history_and_measuring_pages_does_not_remove_index(self):
        anchors = []
        for path in ("a.db", "b.db"):
            store = Store(self.root / path, actor="reader")
            seed(store, 15)
            before = store.audit(diagnostics=True)
            anchors.append(before["anchor"])
            space = storage(store)
            self.assertGreater(space["database_bytes"], space["search_index_bytes"])
            self.assertGreater(space["search_index_bytes"], 0)
            self.assertTrue(before["index_ready"])
            self.assertEqual(before, store.audit(diagnostics=True))
            self.assertEqual(before["events"], 21)
        self.assertEqual(anchors[0], anchors[1])

    def test_incomplete_measurements_duplicate_writers_and_changed_quantiles_are_rejected(self):
        trial = timings([0.001] * ROUNDS)
        with self.assertRaises(RuntimeError):
            _latency(trial, ROUNDS + 1)
        with self.assertRaises(RuntimeError):
            _latency(dict(trial, p95=0), ROUNDS)
        roles = ["claimed", "conflict", "reader_rev1", "reader_rev2", "reader_rev2"]
        clients = [dict(pid=i + 1, actor=f"client-{i}", rows=[(role, 0.001)] * ROUNDS)
                   for i, role in enumerate(roles)]
        race = dict(rounds=ROUNDS, clients=clients,
                    latency=dict(claimed=trial, conflict=trial, reader=timings([0.001] * (ROUNDS * 3))))
        self.assertEqual(_race(race)["claimed"]["n"], ROUNDS)
        clients[1]["rows"][0] = ("claimed", 0.001)
        with self.assertRaises(RuntimeError):
            _race(race)

    def test_prefix_replay_interruption_and_conflicting_edits(self):
        report = sync_trial(self.root, 5)
        self.assertEqual(report["after_abort"]["events"], 5)
        self.assertEqual(report["received"], report["retry"])
        fork = report["concurrent_edits"]
        self.assertNotEqual(fork["source"]["anchor"], fork["receiver"]["anchor"])
        self.assertEqual(fork["receiver"], report["receiver_ahead"]["receiver"])

    def test_independent_tasks_still_fork_and_bad_prefix_cannot_authorize_append(self):
        a, b = Store(self.root / "a"), Store(self.root / "b")
        a.create_task("Common", "Goal", "Read", WORKSPACE)
        shared = transfer(a, b, Prefix())
        a.create_task("Left", "Goal", "Read", WORKSPACE)
        before = b.audit(WORKSPACE)
        for invalid in (Prefix(1, "b" * 64), Prefix(2, shared.digest)):
            with self.assertRaises(ConflictError):
                transfer(a, b, invalid)
            self.assertEqual(before, b.audit(WORKSPACE))
        b.create_task("Right", "Goal", "Read", WORKSPACE)
        before = b.audit(WORKSPACE)
        with self.assertRaises(ConflictError):
            transfer(a, b, shared)
        self.assertEqual(before, b.audit(WORKSPACE))
        self.assertEqual(b.bootstrap(WORKSPACE)["tasks"][0]["title"], "Right")

    def test_transfer_rejects_scoped_mixed_and_corrupt_journals(self):
        a, b = Store(self.root / "a"), Store(self.root / "b")
        with self.assertRaises(ValueError):
            transfer(a, a, Prefix())
        with self.assertRaises(ValueError):
            transfer(Store(a.path, scope=WORKSPACE), b, Prefix())
        a.create_task("Common", "Goal", "Read", WORKSPACE)
        a.create_task("Hidden", "Goal", "Read", "other")
        with self.assertRaises(ValueError):
            transfer(a, b, Prefix())
        other = Store(self.root / "other")
        other.create_task("Common", "Goal", "Read", WORKSPACE)
        other.create_task("Corrupted", "Goal", "Read", WORKSPACE)
        with other._tx(write=True) as conn:
            conn.execute("DROP TRIGGER events_no_update")
            conn.execute("UPDATE events SET digest=? WHERE seq=2", ("e" * 64,))
        with self.assertRaises(IntegrityError):
            transfer(other, b, Prefix())
        self.assertEqual(b.audit(WORKSPACE)["events"], 0)
