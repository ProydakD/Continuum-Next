"""Дополнительные проверки целостности агрегата, без чтения готовых исходов."""
from pathlib import Path
import tempfile
import unittest

from experiments.cn_costs import digest
from experiments.cn_results import contrasts, verify_inventory


class RecountTests(unittest.TestCase):
    def setUp(self):
        self.truth = [dict(project=name, step=i, refusal=i > 1)
                      for name in ("red", "blue") for i in (1, 2)]
        self.pairs = [dict(project=r["project"], step=r["step"], control="B2",
                           left={"correct_final": r["project"] == "red"},
                           right={"correct_final": r["project"] == "blue"}) for r in self.truth]

    def test_quality_uses_solvable_only_and_whole_project_differences(self):
        pairs = contrasts(self.pairs, self.truth, {"B2"}, pilot=True)["B2"]
        self.assertEqual(pairs["candidate_only"], 1)
        self.assertEqual(pairs["control_only"], 1)
        self.assertEqual(pairs["both"] + pairs["neither"], 0)
        self.assertEqual(pairs["illustration_only"]["project_differences"], [-1, 1])
        self.assertNotIn("illustration_only", contrasts(self.pairs, self.truth, {"B2"})["B2"])

    def test_duplicate_does_not_replace_a_missing_pair(self):
        with self.assertRaisesRegex(ValueError, "duplicate quality pair"):
            contrasts([self.pairs[0]] * 2, self.truth, {"B2"})
        with self.assertRaisesRegex(ValueError, "missing quality pair"):
            contrasts(self.pairs[1:], self.truth, {"B2"})

    def test_inventory_detects_an_unreported_file_and_an_overwritten_result(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            artifact = root / "observations"
            artifact.write_bytes(b"on record")
            (root / "SHA256SUMS").write_bytes(f"{digest(artifact)}  observations\n".encode())
            self.assertEqual(verify_inventory(root), 1)
            (root / "unreported").touch()
            with self.assertRaisesRegex(ValueError, "unregistered"):
                verify_inventory(root)
            artifact.write_bytes(b"not the same")
            with self.assertRaisesRegex(ValueError, "changed evidence"):
                verify_inventory(root)
