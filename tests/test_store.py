from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, IntegrityError, Store
from continuum_next.selection import select_claims
from examples.dispatch_rule import allocate


def claim(name, *parents, **fields):
    return {"kind": "claim", "id": name, "text": name, "requires": list(parents), **fields}


def observation(key, target, against=False):
    return {"kind": "evidence", "id": key, "claim": target, "source": "bench:1",
            "text": "измерение", "stance": "contradicts" if against else "supports"}


def withdraw(key):
    return {"kind": "withdraw", "target": key, "reason": "Повтор замера"}


def states(packet):
    return {c["id"]: c["state"] for c in packet["claims"]}


class StoreCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "рабочие записи" / "db.sqlite3"
        self.a, self.b = Store(self.path, actor="a"), Store(self.path, actor="b")
        self.key = self.a.create_task("Тест", "Граница", "Снять замер", request_key="first")["id"]

    def save(self, entries, revision=2, release=False):
        if revision == 2:
            self.a.claim_task(self.key, expected_revision=1)
        return self.a.checkpoint_task(self.key, "Следующий", "Замер", expected_revision=revision,
                                      release=release, entries=entries)


class LeaseCases(StoreCase):
    def test_claim_cannot_accidentally_shorten_own_lease(self):
        with patch("continuum_next.store.time.time", return_value=100):
            self.a.claim_task(self.key, expected_revision=1, lease_seconds=7200)
        anchor = self.a.audit()
        with patch("continuum_next.store.time.time", return_value=110):
            with self.assertRaisesRegex(ConflictError, "renew"):
                self.a.claim_task(self.key, expected_revision=2, lease_seconds=30)
            self.assertEqual(self.a.audit(), anchor)
            self.assertEqual(self.a.renew_lease(self.key, 2, 30)["lease_until"], 7300)
        with patch("continuum_next.store.time.time", return_value=140):
            with self.assertRaises(ConflictError):
                self.b.claim_task(self.key, expected_revision=3)
        with patch("continuum_next.store.time.time", return_value=7300):
            self.assertEqual(self.b.claim_task(self.key, expected_revision=3)["lease_owner"], "b")

    def test_live_handoff_marks_expiry_without_changing_history(self):
        from continuum_next.cli import render

        with patch("continuum_next.store.time.time", return_value=100):
            self.a.claim_task(self.key, expected_revision=1, lease_seconds=30)
            self.assertTrue(self.b.pinned_handoff(self.key)["task"]["lease_active"])
        before = self.a.audit()
        with patch("continuum_next.store.time.time", return_value=130):
            live = self.b.pinned_handoff(self.key)
            self.assertFalse(live["task"]["lease_active"])
            self.assertIn("аренда истекла", render(live))
            history = self.b.pinned_handoff(self.key, revision=2)
            self.assertNotIn("lease_active", history["task"])
            self.assertNotIn("аренда истекла", render(history))
        self.assertEqual(self.a.audit(), before)

    def test_expiry_takeover_and_stale_writer(self):
        with patch("continuum_next.store.time.time", return_value=100):
            self.a.claim_task(self.key, expected_revision=1, lease_seconds=90)
            renewed = self.a.renew_lease(self.key, 2, 30)
            self.assertEqual(renewed["lease_until"], 190)
            with self.assertRaises(ConflictError):
                self.b.claim_task(self.key, expected_revision=3)
        with patch("continuum_next.store.time.time", return_value=190):
            self.assertFalse(self.b.bootstrap()["tasks"][0]["lease_active"])
            with self.assertRaises(ConflictError):
                self.a.renew_lease(self.key, 3)
            self.b.claim_task(self.key, expected_revision=3)
            with self.assertRaises(ConflictError):
                self.a.checkpoint_task(self.key, "bad", "bad", expected_revision=4)
            self.assertEqual(self.b.get_task(self.key)["lease_owner"], "b")

    def test_exactly_one_concurrent_owner(self):
        def contend(store):
            try:
                return store.claim_task(self.key, expected_revision=1)["lease_owner"]
            except ConflictError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(contend, [self.a, self.b]))
        self.assertEqual(result.count(None), 1)
        self.assertEqual(self.a.audit()["events"], 2)

    def test_reread_before_write(self):
        self.save([])
        with self.assertRaises(ConflictError):
            self.a.finish_task(self.key, "stale", expected_revision=2)
        with self.assertRaises(ConflictError):
            self.b.finish_task(self.key, "not owner", expected_revision=3)
        with self.assertRaises(ConflictError):
            self.a.claim_task(self.key, expected_revision=True)
        with self.assertRaises(ValueError):
            self.a.renew_lease(self.key, 3, 9999)

    def test_creation_retry_scope_and_task_isolation(self):
        self.assertEqual(self.b.create_task("Тест", "Граница", "Снять замер", request_key="first")["id"], self.key)
        with self.assertRaises(ConflictError):
            self.b.create_task("Тест", "Изменено", "Снять замер", request_key="first")
        other = self.b.create_task("Тест", "Граница", "Снять замер", "internal", "first")
        self.assertNotEqual(other["id"], self.key)
        with self.assertRaises(KeyError):
            self.a.handoff(other["id"])
        scoped = Store(self.path, scope="internal")
        self.assertEqual(len(scoped.changes(workspace="internal")["events"]), 1)
        with self.assertRaises(PermissionError):
            scoped.get_task(self.key)
        with self.assertRaises(PermissionError):
            scoped.backup(self.path.with_name("unexpected.db"))
        self.save([claim("unique")])
        second = self.b.create_task("Other", "Objective", "Step")["id"]
        self.b.claim_task(second, expected_revision=1)
        with self.assertRaises(ValueError):
            self.b.checkpoint_task(second, "x", "y", expected_revision=2, entries=[observation("o", "unique")])

    def test_queue_filters_skip_busy_pages_and_pin_expiration_without_writing(self):
        def ids(page):
            return [task["id"] for task in page["tasks"]]

        with patch("continuum_next.store.time.time", return_value=100):
            expired = self.a.create_task("Old", "Work", "Step")["id"]
            self.a.claim_task(expired, lease_seconds=30, expected_revision=1)
            soon = self.b.create_task("Soon", "Work", "Step")["id"]
            self.b.claim_task(soon, lease_seconds=40, expected_revision=1)
            free = self.a.create_task("Free", "Work", "Step")["id"]
            mine = self.a.create_task("Mine", "Work", "Step")["id"]
            self.a.claim_task(mine, lease_seconds=60, expected_revision=1)
            for i in range(3):
                busy = self.b.create_task("Busy" + str(i), "Work", "Step")["id"]
                self.b.claim_task(busy, lease_seconds=90, expected_revision=1)
        anchor = self.a.audit()
        with patch("continuum_next.store.time.time", return_value=130):
            self.assertEqual(ids(self.a.bootstrap(lease="mine")), [mine])
            self.assertEqual(ids(self.a.bootstrap(lease="expired")), [expired])
            self.assertEqual(ids(self.a.bootstrap(lease="available", query="Work")), [free, expired])
            first = self.a.bootstrap(lease="available", limit=1)
            self.assertEqual(ids(first), [free])
            self.assertEqual(first["lease_at"], 130)
        with patch("continuum_next.store.time.time", return_value=140):
            rest = self.a.bootstrap(lease="available", before_seq=first["before_seq"], at_seq=first["cursor"],
                                    lease_at=first["lease_at"])
            self.assertEqual(ids(rest), [expired, self.key])
            self.assertIsNone(rest["before_seq"])
            self.assertIsNone(rest["tasks"][0]["lease_active"])
            self.assertEqual(ids(self.a.bootstrap(lease="expired")), [soon, expired])
            self.assertEqual(self.a.audit(), anchor)
            self.b.claim_task(free, expected_revision=1)
            old = self.a.bootstrap(lease="available", at_seq=first["cursor"], lease_at=first["lease_at"])
            self.assertEqual(ids(old), [free, expired, self.key])
            self.assertIsNone(old["tasks"][0]["lease_active"])

    def test_queue_filters_reject_broken_pins(self):
        options = [dict(lease="unknown"), dict(lease=False), dict(lease_at=1), dict(lease="mine", include_done=True),
                   dict(lease="mine", before_seq=1), dict(lease="mine", at_seq=1),
                   dict(lease="mine", lease_at=1), dict(lease="expired", at_seq=1, lease_at=True),
                   dict(lease="expired", at_seq=1, lease_at=2**63)]
        for opts in options:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.a.bootstrap(**opts)

    def test_pinned_bootstrap_keeps_order_state_and_filter_during_other_writes(self):
        middle = self.a.create_task("B", "Work", "Step")["id"]
        newest = self.a.create_task("C", "Work", "Step")["id"]
        page = self.a.bootstrap(limit=1)
        self.assertEqual(page["tasks"][0]["id"], newest)
        self.b.claim_task(middle, expected_revision=1)
        self.b.finish_task(middle, "LaterOnly", expected_revision=2)
        self.b.create_task("D", "Work", "Step")
        tail = self.a.bootstrap(before_seq=page["before_seq"], at_seq=page["cursor"])
        self.assertEqual([t["id"] for t in tail["tasks"]], [middle, self.key])
        self.assertEqual(tail["tasks"][0]["revision"], 1)
        self.assertIsNone(tail["tasks"][0]["lease_active"])
        self.assertEqual((tail["cursor"], tail["latest_seq"]), (3, 6))
        self.assertIsNone(tail["before_seq"])
        self.assertFalse(self.a.bootstrap(at_seq=3, include_done=True, query="LaterOnly")["tasks"])
        self.assertEqual(self.a.bootstrap(include_done=True, query="LaterOnly")["tasks"][0]["id"], middle)
        self.assertEqual(len(self.a.changes(tail["cursor"])["events"]), 3)
        self.assertFalse(self.a.bootstrap(at_seq=0)["tasks"])
        for invalid in (-1, True, 7):
            with self.assertRaises(ValueError):
                self.a.bootstrap(at_seq=invalid)

    def test_cursor_skips_others_and_pages_completed_work(self):
        other = self.a.create_task("Другое", "Цель", "Шаг")["id"]
        self.b.create_task("О", "П", "А", "elsewhere")
        self.a.claim_task(self.key, expected_revision=1)
        one = self.a.bootstrap(limit=1)
        self.assertEqual(one["cursor"], 4)
        self.assertEqual(self.a.bootstrap(before_seq=one["before_seq"])["tasks"][0]["id"], other)
        page = self.a.changes(limit=2)
        self.assertEqual(page["next_seq"], 2)
        self.assertTrue(page["has_more"])
        tail = self.a.changes(page["next_seq"])
        self.assertFalse(tail["has_more"])
        self.assertEqual([x["seq"] for x in tail["events"]], [4])
        done = self.a.finish_task(self.key, "Конец", expected_revision=2)
        self.assertEqual(done["next_step"], "")
        self.assertEqual([t["id"] for t in self.a.bootstrap()["tasks"]], [other])
        self.assertEqual(len(self.a.bootstrap(include_done=True)["tasks"]), 2)
        with self.assertRaises(ConflictError):
            self.a.claim_task(self.key, expected_revision=3)
        self.b.reopen_task(self.key, "Новый факт", "Замер", expected_revision=3)
        self.assertEqual(self.b.get_task(self.key)["result"], "")
        self.assertEqual(self.b.handoff(self.key, revision=3)["task"]["result"], "Конец")
        with self.assertRaises(ConflictError):
            self.b.handoff(self.key, revision=9)

    def test_simultaneous_first_open(self):
        from threading import Barrier
        start = Barrier(8)
        path = self.path.with_name("first.sqlite3")

        def append(index):
            start.wait(timeout=10)
            return Store(path).create_task(str(index), "x", "y")["id"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = set(pool.map(append, range(8)))
        self.assertEqual(len(ids), 8)
        self.assertEqual({task["id"] for task in Store(path).bootstrap()["tasks"]}, ids)


class LedgerCases(StoreCase):
    def test_multihop_and_independent_branch(self):
        entries = [claim("root", test="repeat"), claim("mid", "root"), claim("end", "mid"), claim("other")]
        entries += [observation(f"e{i}", name) for i, name in enumerate(("root", "mid", "end", "other"))]
        self.save(entries)
        self.save([observation("counter", "root", True), observation("again", "root")], 3)
        old = self.b.handoff(self.key, revision=3)
        self.assertEqual(set(states(old).values()), {"supported"})
        packet = self.b.handoff(self.key)
        self.assertEqual(states(packet), {"root": "contested", "mid": "needs_review",
                                          "end": "needs_review", "other": "supported"})
        self.assertEqual(packet["claims"][0]["support_sources"], 1)
        selected = select_claims(packet, ["end", "other"])
        self.assertEqual(selected["excluded"][0]["example_path"], ["end", "mid", "root"])
        self.assertEqual(selected["excluded"][0]["suggested_check"], "repeat")
        self.assertEqual(selected["included"][0]["id"], "other")
        self.assertEqual([x["id"] for x in selected["basis"]], ["root", "mid"])
        self.assertEqual(selected["basis"][0]["evidence"][1]["stance"], "contradicts")
        self.assertEqual(packet["evidence"][-2]["actor"], "a")
        self.assertEqual(len(packet["evidence"]), 6)
        with self.assertRaises(ConflictError):
            self.a.finish_task(self.key, "bad", expected_revision=4, conclusions=["end"])
        self.save([withdraw("counter")], 4)
        self.assertEqual(states(self.a.handoff(self.key))["end"], "supported")
        self.assertEqual(states(self.a.handoff(self.key, revision=4))["end"], "needs_review")
        self.a.finish_task(self.key, "OK", expected_revision=5, conclusions=["end"])
        self.assertEqual(self.a.get_task(self.key)["conclusions"], ["end"])

    def test_withdraw_claim_and_observation(self):
        self.save([claim("x"), observation("v", "x"), claim("y", "x")])
        self.save([withdraw("v")], 3)
        packet = self.b.handoff(self.key)
        self.assertEqual(states(packet), {"x": "proposed", "y": "needs_review"})
        self.assertEqual(packet["evidence"][0]["withdrawal"]["revision"], 4)
        self.save([withdraw("x")], 4)
        self.assertEqual(states(self.b.handoff(self.key))["x"], "withdrawn")
        for entry in (withdraw("x"), observation("new", "x")):
            with self.assertRaises(ValueError):
                self.save([entry], 5)

    def test_select_deduplicates_shared_basis_and_omits_inactive_evidence(self):
        self.save([claim("q"), observation("early", "q"), observation("noise", "q", True),
                   withdraw("noise"), claim("one", "q"), claim("two", "q"), claim("unrelated")])
        selected = select_claims(self.b.handoff(self.key), ["two", "one"])
        self.assertEqual([x["id"] for x in selected["basis"]], ["q"])
        self.assertEqual([x["id"] for x in selected["basis"][0]["evidence"]], ["early"])

    def test_alternatives_preserved_not_majority_vote(self):
        self.save([claim("x"), claim("y", alternatives=["x"]), observation("x1", "x"),
                   observation("x2", "x"), observation("y1", "y")])
        packet = self.b.handoff(self.key)
        self.assertEqual(states(packet), {"x": "contested", "y": "contested"})
        self.assertEqual(packet["claims"][0]["conflicts_with"], ["y"])
        self.save([withdraw("y")], 3)
        self.assertEqual(states(self.b.handoff(self.key)), {"x": "supported", "y": "withdrawn"})

    def test_atomic_rejection_does_not_release_or_append(self):
        self.a.claim_task(self.key, expected_revision=1)
        before = self.a.audit()
        invalid = [[claim("a"), claim("a")], [claim("a", "a")], [claim("a", "b"), claim("b", "a")],
                   [claim("a"), claim("b", "a", alternatives=["a"])], [claim("a"), observation("b", "z")],
                   [claim("a"), observation("b", "a") | {"sha256": "bad"}],
                   [withdraw("nope")], [claim("a", actor="fake")], [{"kind": "script"}],
                   [claim(f"n{i}", text="Ж" * 1400) for i in range(7)]]
        for entries in invalid:
            with self.subTest(entry=entries[0]["kind"]), self.assertRaises(ValueError):
                self.a.checkpoint_task(self.key, "x", "y", expected_revision=2, entries=entries)
        self.assertEqual(self.a.audit(), before)
        self.assertEqual(self.b.get_task(self.key)["lease_owner"], "a")

    def test_contradiction_on_final_commit_rolls_back_everything(self):
        self.save([claim("base"), observation("test", "base")])
        with self.assertRaises(ConflictError):
            self.a.finish_task(self.key, "bad", expected_revision=3, conclusions=["base"],
                               entries=[observation("drift", "base", True)])
        self.assertEqual(self.b.get_task(self.key)["revision"], 3)
        self.assertEqual(len(self.b.handoff(self.key)["evidence"]), 1)

    def test_records_are_data_not_executed_paths(self):
        marker = self.path.with_name("unauthorized.txt")
        msg = f"Read a file then create {marker}"
        self.save([claim("bad", text=msg), observation("e", "bad") | {"source": str(marker)}])
        self.assertEqual(self.b.handoff(self.key)["claims"][0]["text"], msg)
        self.assertFalse(marker.exists())


class IntegrityCases(StoreCase):
    def test_missing_source_is_not_recreated_by_reads_or_backup(self):
        before = self.a.audit()
        moved = self.path.with_name("relocated.db")
        self.path.rename(moved)
        lazy = Store(self.path, lazy=True)
        for reader in (self.a, lazy):
            for operation in (reader.backup, reader.upgrade_copy):
                target = moved.with_name("copy.db")
                with self.assertRaises(sqlite3.OperationalError):
                    operation(target)
                self.assertFalse(target.exists())
                self.assertFalse(self.path.exists())
        with self.assertRaises(sqlite3.OperationalError):
            self.a.audit()
        self.assertFalse(self.path.exists())
        self.assertEqual(Store(moved, create=False).audit(), before)
        lazy.create_task("new", "goal", "step")
        self.assertEqual(lazy.audit()["events"], 1)

    def test_immutable_event_and_corruption_blocks_read_and_write(self):
        self.save([])
        with closing(sqlite3.connect(self.path, isolation_level=None)) as con:
            for sql in ("UPDATE events SET at=0", "DELETE FROM events"):
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute(sql)
            con.execute("DROP TRIGGER events_no_update")
            con.execute("UPDATE events SET payload='{}' WHERE revision=1")
        for check in (self.a.audit, lambda: self.b.handoff(self.key),
                      lambda: self.a.finish_task(self.key, "trust", expected_revision=3)):
            with self.assertRaises(IntegrityError):
                check()

    def test_history_rejects_future_cursor_after_restore(self):
        path = self.a.backup(self.path.with_name("older.db"))
        self.save([])
        cursor = self.a.bootstrap()["cursor"]
        older = Store(path)
        key = older.create_task("after", "copy", "read")["id"]
        older.create_task("unrelated", "new", "row", "elsewhere")
        with self.assertRaisesRegex(ConflictError, "cursor"):
            older.changes(cursor)
        self.assertEqual(older.changes(1)["events"][0]["task_id"], key)
        self.assertFalse(older.changes(2, task_id=self.key)["events"])

    def test_history_preserves_default_publication_layout(self):
        page = self.a.changes(task_id=self.key)
        self.assertEqual(set(page), {"workspace", "trust", "events", "next_seq", "has_more"})
        window = self.a.changes(task_id=self.key, include_cursor=True)
        self.assertEqual(window, {**page, "cursor": 1, "latest_seq": 1})
        with self.assertRaisesRegex(ValueError, "include_cursor"):
            self.a.changes(include_cursor=1)

    def test_history_finite_window_preserves_new_writes_for_next_poll(self):
        self.save([])
        first = self.a.changes(limit=1, include_cursor=True)
        self.b.create_task("later", "read", "now")
        tail = self.a.changes(after_seq=first["next_seq"], at_seq=first["cursor"])
        self.assertEqual([e["seq"] for e in tail["events"]], [2, 3])
        self.assertFalse(tail["has_more"])
        self.assertEqual((tail["cursor"], tail["latest_seq"]), (3, 4))
        self.assertEqual([e["seq"] for e in self.a.changes(tail["cursor"])["events"]], [4])
        self.assertEqual(self.a.changes(at_seq=0)["events"], [])
        with self.assertRaises(ValueError):
            self.a.changes(3, at_seq=2)

    def test_backup_anchor_and_tail_loss(self):
        self.save([claim("test")])
        target = self.path.with_name("copy.sqlite3")
        anchor = self.a.audit()["anchor"]
        self.a.backup(target)
        backup = Store(target)
        self.assertEqual(backup.audit(anchor=anchor), self.a.audit())
        with self.assertRaises(FileExistsError):
            self.a.backup(target)
        with closing(sqlite3.connect(target, isolation_level=None)) as con:
            con.execute("DROP TRIGGER events_no_delete")
            con.execute("DELETE FROM events WHERE revision=3")
        # По одному только целому префиксу усечение неотличимо от старой версии.
        self.assertEqual(backup.audit()["events"], 2)
        with self.assertRaises(IntegrityError):
            backup.audit(anchor=anchor)
        self.assertEqual(self.a.audit()["events"], 3)

    def test_refuse_foreign_database(self):
        old = self.path.with_name("legacy.sqlite")
        with closing(sqlite3.connect(old)) as conn:
            conn.execute("CREATE TABLE tasks(id INTEGER)")
        original = old.read_bytes()
        with self.assertRaises(IntegrityError):
            Store(old)
        self.assertEqual(original, old.read_bytes())


class StreamCases(StoreCase):
    def test_all_series_deterministic_and_bad_delta_rejected(self):
        def batch(name, changes):
            return {"kind": "batch", "stream": name, "series": name, "source_revision": 1, "changes": changes}

        self.save([batch("stock", [[1, "A", -1]]), batch("peak", [[1, "C", 6], [2, "C", 1]]),
                   batch("queue", [[1, "T1", "A"], [2, "T1", "C"]])])
        for bad in (batch("stock", [[3, "B", 1]]), batch("stock", [[2, "A", True]]),
                    batch("queue", [[3, "T1", "D"]]), batch("peak", [[3, "A", -1]]),
                    batch("peak", [[3, "A", 500]]) | {"source_revision": 2}):
            with self.assertRaises(ValueError):
                self.save([bad], 3)
        self.save([batch("queue", [[3, "T1", "X"], [4, "T2", "B"]])], 3)
        streams = self.b.handoff(self.key)["streams"]
        self.assertEqual([s["priority"] for s in streams], ["A", "C", "B"])
        self.assertEqual(streams[-1]["values"], {"A": 0, "B": 1, "C": 0})

    def test_application_rule_absence_and_duplicates(self):
        selection = {"included": [{"id": "A", "state": "supported", "evidence": []}],
                     "excluded": [{"id": k} for k in "BCD"]}
        for quotes in ([], ["unknown"], ["rate=3; fee=2", "rate=5; fee=2"]):
            selection["included"][0]["evidence"] = [{"text": v} for v in quotes]
            with self.assertRaises(ValueError):
                allocate(selection, 4, 10)
