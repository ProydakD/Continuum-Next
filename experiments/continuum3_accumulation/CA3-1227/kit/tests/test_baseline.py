import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import baseline


class BaselineTests(unittest.TestCase):
    def test_duplicates_cannot_replace_missing_rows(self):
        with self.assertRaises(baseline.Mismatch):
            baseline.unique([{"id": 1}, {"id": 1}], "id", 2)

    def test_paired_savings_can_disagree_with_total_time(self):
        times = [(2, 1), (50, 100)]
        self.assertAlmostEqual(baseline.savings(times), -0.25)
        self.assertGreater(1 - 52 / 101, 0)

    def test_invalid_repo_does_not_leak_path(self):
        with tempfile.TemporaryDirectory() as d:
            proc = subprocess.run([sys.executable, "-B", baseline.__file__, "--repo", d + "/missing"],
                                  capture_output=True)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, b"")
            self.assertNotIn(Path(d).name, proc.stdout.decode())
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "fail")
            self.assertIn(baseline.REV, report["hint"])
