from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import IntegrityError, Store


class StorageLab(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store(self.root / "source.db")
        self.key = self.store.create_task("A", "B", "C")["id"]
        self.target = self.root / "copy.db"

    def test_failed_audit_never_publishes(self):
        before = set(self.root.iterdir())

        def reject(*args):
            self.assertFalse(self.target.exists())
            raise IntegrityError("reject")

        with patch.object(Store, "audit", reject), self.assertRaisesRegex(IntegrityError, "reject"):
            self.store.backup(self.target)
        self.assertEqual(set(self.root.iterdir()), before)

    def test_competing_publisher_wins(self):
        def publish(*args):
            self.target.write_bytes(b"other")

        with patch.object(Store, "audit", publish), self.assertRaises(FileExistsError):
            self.store.backup(self.target)
        self.assertEqual(self.target.read_bytes(), b"other")

    def test_collision_at_publication(self):
        import os
        from continuum_next.store import _publish_backup

        staged = self.root / "staged"
        staged.write_bytes(b"new")
        self.target.write_bytes(b"old")
        with self.assertRaises(FileExistsError):
            _publish_backup(staged, self.target)
        self.assertEqual(self.target.read_bytes(), b"old")
        if os.name == "nt":
            with patch("os.link", side_effect=OSError("unsupported")):
                self.store.backup(self.root / "second.db")

    def test_sidecar_appearing_during_audit(self):
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                sidecar = Path(str(self.target) + suffix)
                with patch.object(Store, "audit", side_effect=lambda name: sidecar.write_bytes(b"busy")):
                    with self.assertRaisesRegex(FileExistsError, "sidecars"):
                        self.store.backup(self.target)
                self.assertFalse(self.target.exists())
                self.assertEqual(sidecar.read_bytes(), b"busy")
                sidecar.unlink()

    def test_backup_copies_only_committed_wal(self):
        with self.store._tx() as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            writer.commit()
            self.store.create_task("committed", "B", "C")
            self.assertGreater(Path(str(self.store.path) + "-wal").stat().st_size, 0)
            expected = self.store.audit()
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("PRAGMA user_version=999")
            self.assertEqual(writer.execute("PRAGMA user_version").fetchone()[0], 999)
            self.store.backup(self.target)
            writer.rollback()
        self.assertEqual(expected["tasks"], 2)
        self.assertEqual(Store(self.target, create=False).audit(), expected)
        self.assertEqual(self.store.audit(), expected)

    def test_audit_counts_all_revisions_in_workspace(self):
        from continuum_next.store import _digest

        self.assertEqual(self.store.audit("empty")["events"], 0)
        self.store.create_task("Outside", "B", "C", workspace="other")
        other = self.store.create_task("Second", "B", "C")
        current = self.store.claim_task(self.key, expected_revision=1)
        heads = {self.key: current["head"], other["id"]: other["head"]}
        anchor = _digest({"workspace": "lab", "heads": heads})
        self.assertEqual(self.store.audit(anchor=anchor),
                         {"tasks": 2, "events": 3, "workspace": "lab", "anchor": anchor})

    def test_acquire_compares_nulls_and_extra_columns(self):
        from continuum_next.staged_index import acquire

        with self.store._tx(write=True) as conn:
            conn.execute('ALTER TABLE events ADD COLUMN "extra""column" TEXT')
            conn.execute("CREATE TEMP TABLE staged_events AS SELECT * FROM events")
            self.assertTrue(acquire(conn, "lab"))
            conn.execute("UPDATE staged_events SET request_key=''")
            self.assertFalse(acquire(conn, "lab"))
            conn.execute('UPDATE staged_events SET request_key=NULL, "extra""column"=1')
            self.assertFalse(acquire(conn, "lab"))
            conn.execute("ALTER TABLE events ADD COLUMN later TEXT")
            self.assertFalse(acquire(conn, "lab"))

    def test_pinned_history_matches_newer_backup(self):
        path = self.root / "task.jsonl"
        decode = self.store._decode
        peer = Store(self.store.path, actor="writer")

        def advance(row):
            event = decode(row)
            peer.claim_task(self.key, expected_revision=1)
            peer.backup(self.target)
            return event

        with patch.object(self.store, "_decode", side_effect=advance):
            receipt = self.store.export_history(self.key, path)
        restored = Store(self.target, create=False)
        self.assertEqual(receipt["revision"], 1)
        self.assertEqual(restored.get_task(self.key)["revision"], 2)
        with self.assertRaises(IntegrityError):
            restored.check_history(self.key, path)
        verified = restored.check_history(self.key, path, revision=receipt["revision"])
        self.assertEqual(verified["sha256"], receipt["sha256"])
