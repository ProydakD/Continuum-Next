from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from experiments.cn_local_pilot.protocol import (
    HERE, digest, encode, files_at, inspect_panel, read, register, snapshot, write,
)
from experiments.cn_local_pilot.replay import replay
from experiments.cn_local_pilot.scoring import recount


TEST_MODULE = b"""
import { it, expect } from './runner.mjs';
import { square } from './source.mts';
it("base", () => expect(square(1)).toBe(1));
it("changed", () => expect(square(3)).toBe(9));
"""


def example(root):
    states = ["x", "x * x", "x ** 2"]
    family = dict(pairs=[], excluded=0, excluded_initial=0)
    for n in range(2):
        pair = {}
        for offset, label in enumerate(("before", "after")):
            folder = root / "f01" / f"t{n + 1:02d}" / label
            folder.mkdir(parents=True)
            version = n + offset
            expression = states[version]
            (folder / "source.mts").write_bytes(f"export const square = (x: number) => {expression};".encode())
            (folder / "test.mts").write_bytes(TEST_MODULE)
            result = [True, bool(version)]
            pair[label] = dict(raw=result, clean=result, snapshot=snapshot(files_at(folder)))
        family["pairs"].append(pair)
    write(root / "index.json", dict(families=[family], preparation_ns=0, preparation_calls=0,
                                    runner=sha256((HERE / "runner.mjs").read_bytes()).hexdigest()))


class PilotRegistration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "panel"
        self.out = self.root.parent / "public"
        example(self.root)

    def test_equivalence_chronology_and_harmless_change(self):
        panels, _, _ = inspect_panel(self.root)
        self.assertEqual(len(panels[0]["steps"]), 3)
        self.assertEqual((panels[0]["safe"], panels[0]["changed"]), (1, 1))
        index = read(self.root / "index.json")
        index["families"][0]["pairs"][0]["before"]["raw"][1] = True
        write(self.root / "index.json", index)
        with self.assertRaisesRegex(ValueError, "equivalence"):
            inspect_panel(self.root)
        index["families"][0]["pairs"][0]["before"]["raw"][1] = False
        path = self.root / "f01" / "t02" / "before"
        (path / "source.mts").write_bytes(b"unrelated")
        index["families"][0]["pairs"][1]["before"]["snapshot"] = snapshot(files_at(path))
        write(self.root / "index.json", index)
        with self.assertRaisesRegex(ValueError, "chronological"):
            inspect_panel(self.root)

    def test_no_attempts_are_not_zero_assignments(self):
        with patch("experiments.cn_local_pilot.protocol.versions", return_value={}):
            register(self.root, self.out, "a" * 64)
        metrics = recount(self.out)
        self.assertFalse(metrics["complete"])
        self.assertEqual(metrics["pairs"]["incomplete"], 3)
        for row in metrics["strategies"].values():
            self.assertEqual((row["agreed"], row["assigned"]), (0, 3))
            self.assertIsNone(row["p50_ns"])
            self.assertIsNone(row["ns_per_success"])
        jobs = read(self.out / "assignments.json")
        jobs.pop()
        write(self.out / "assignments.json", jobs)
        with self.assertRaisesRegex(ValueError, "registration"):
            recount(self.out)

    def test_private_input_drift(self):
        with patch("experiments.cn_local_pilot.protocol.versions", return_value={}):
            register(self.root, self.out, "a" * 64)
        (self.root / "f01" / "t01" / "before" / "source.mts").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed snapshot"):
            replay(self.root, self.out)

    def test_product_reader_isolated_recount_and_corruption(self):
        if not shutil.which("node") or not subprocess.check_output(
                ["node", "--version"], text=True, timeout=10).startswith("v24."):
            self.skipTest("local replay requires Node 24")
        register(self.root, self.out, "b" * 64)
        initial = replay(self.root, self.out)
        self.assertTrue(initial["complete"])
        with patch("experiments.cn_local_pilot.replay.trial", side_effect=AssertionError):
            self.assertEqual(replay(self.root, self.out), initial)
        self.root.rename(self.root.with_name('offline'))
        self.assertEqual(recount(self.out), initial)
        for file in self.out.iterdir():
            self.assertNotIn("square", file.read_text(encoding="utf-8"))
        path = self.out / "trials.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 6)
        trials = [json.loads(line) for line in lines]
        self.assertEqual([len(r["prefix"]) for r in trials], [0, 0, 1, 1, 2, 2])
        self.assertEqual(trials[0]["prefix_hash"], trials[1]["prefix_hash"])
        self.assertTrue(all(r["observed_tests"] == 1 for r in trials))
        self.assertEqual({r["strategy"]: r["selected"] for r in trials[2:4]}, {"N1": "b", "S0": "a"})
        path.write_text("\n".join(lines[:-1]), encoding="utf-8")
        partial = recount(self.out)
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["pairs"]["incomplete"], 1)
        missing = partial["strategies"][trials[-1]["strategy"]]
        self.assertEqual((missing["assigned"], missing["observed"]), (3, 2))
        path.write_text("\n".join(lines + [lines[-1]]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            recount(self.out)
        lines[0] = encode(dict(trials[0], snapshot="0" * 64))
        path.write_text("\n".join(lines), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "snapshot"):
            recount(self.out)
        future = trials[-1]["prefix"]
        lines[0] = encode(dict(trials[0], prefix=future, prefix_hash=digest(future)))
        path.write_text("\n".join(lines), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "future"):
            recount(self.out)
