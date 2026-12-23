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
