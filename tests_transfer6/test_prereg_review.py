import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from experiments.continuum3_v6.prereg_review.__main__ import (
    BASE, PROTOCOL, WHEEL, best_lower, check_files, digest, required, seal, unique_keys,
)


class FeasibilityTest(unittest.TestCase):
    def test_equal_wins_and_ties(self):
        self.assertAlmostEqual(best_lower(6, False), -0.3628923106122315)
        self.assertAlmostEqual(best_lower(6, True), -0.2858236970856254)
        self.assertEqual(required(1, .05, False), 11)
        self.assertEqual(required(1, -.02, True), 9)
        self.assertEqual(required(0, -.02, True), 306)
        self.assertIsNone(required(.05, .05, False))

    def test_near_threshold_needs_more_projects(self):
        self.assertGreater(required(.06, .05, False), required(.1, .05, False))
        with self.assertRaises(ValueError):
            best_lower(0, True)


class SealTest(unittest.TestCase):
    def test_validate_external_hash_then_registered_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            wheel = root / WHEEL
            wheel.parent.mkdir(parents=True)
            wheel.write_bytes(b"wheel")
            inputs = root / "input.txt"
            inputs.write_bytes(b"input")
            registration = root / "artifacts/continuum3-v6/registration.json"
            registration.parent.mkdir(parents=True)
            data = {
                "protocol": PROTOCOL, "base": BASE, "owner_hold": True, "budget_usd": 10,
                "utc": "2026-12-26T00:00:00Z", "scope": "test", "environment": "test",
                "wheel_sha256": digest(wheel), "files": {"input.txt": digest(inputs)},
                "kit": {"input.txt": digest(inputs)},
            }
            registration.write_bytes(json.dumps(data).encode())
            expected = hashlib.sha256(registration.read_bytes()).hexdigest()
            self.assertEqual(seal(root, root, expected)["root_files"], 1)
            with self.assertRaises(ValueError):
                seal(root, root, "0" * 64)
            inputs.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                seal(root, root, expected)

    def test_ambiguous_names_fail(self):
        with self.assertRaises(ValueError):
            unique_keys([("kit", 1), ("kit", 1)])
        for path in ("../escape", "/absolute", "C:/file", "x//file", "./file"):
            with self.assertRaises(ValueError):
                check_files(Path.cwd(), {path: "0" * 64})
