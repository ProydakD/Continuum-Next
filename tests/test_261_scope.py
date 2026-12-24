"""Регрессия Linux: Git может получить тот же inode и ту же первую запись за секунду."""
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from continuum_next import review_scope


class BranchLifetime(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux" and Path("/usr/bin/stat").exists(), "Linux stat birth time")
    def test_same_reflog_bytes_and_inode_do_not_merge_two_lifetimes(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            project = SimpleNamespace(location=SimpleNamespace(private=root, common=root))
            (root / "HEAD").write_bytes(b"ref: refs/heads/work\n")
            log = root / "logs/refs/heads/work"
            log.parent.mkdir(parents=True)
            record = b"0" * 40 + b" " + b"a" * 40 + b" created\n"
            log.write_bytes(record)
            stamp = subprocess.check_output(["/usr/bin/stat", "--format=%.9W", log])
            if not stamp[:1].isdigit() or stamp.startswith(b"0"):
                self.skipTest("filesystem does not expose birth time")
            with patch.object(review_scope, "_identity", return_value="reused"):
                before = review_scope.branch_identity(project, "a" * 40)
                log.write_bytes(record + b"update\n")
                self.assertEqual(before, review_scope.branch_identity(project, "a" * 40))
                log.unlink()
                log.write_bytes(record)
                after = review_scope.branch_identity(project, "a" * 40)
            self.assertNotEqual(before, after)
            self.assertNotIn("created\n", str(after))

    def test_legacy_branch_invalidation_still_applies_but_later_branch_does_not(self):
        legacy = dict(kind="branch", name="work", commit="a" * 40, epoch="e" * 64)
        current = dict(legacy, birth="123.000000001")
        earlier = dict(legacy, birth="123.000000000")
        for planning in (True, False):
            conn = SimpleNamespace(planning=planning, binding=dict(target=current, origin=dict(branch=current)))
            self.assertTrue(review_scope.applies(conn, legacy))
            self.assertTrue(review_scope.applies(conn, current))
            self.assertFalse(review_scope.applies(conn, earlier))
            self.assertFalse(review_scope.applies(conn, dict(legacy, epoch="f" * 64)))
            conn.binding = dict(target=legacy, origin=dict(branch=legacy))
            with self.assertRaisesRegex(ValueError, "birth time"):
                review_scope.applies(conn, current)
