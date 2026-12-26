"""Публичные отрицательные проверки протокола IV/1 без настоящих закрытых ответов."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from experiments.continuum3_v6.js_judge import block, judge, visible
from experiments.continuum3_v6.js_judge.sandbox import FLAGS, digest, encode


class JudgeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.files = {"index.js": b"original", "package.json": b"{}"}
        self.item = {"project": "demo", "case": "iv-02", "split": "dev",
                     "snapshot": visible.tree_hash(self.files)}
        self.cases = {"iv-02": (self.item, self.files)}
        self.assignment = {**self.item, "arm": "a", "repeat": 0}
        self.submission = {
            "arm": "a", "repeat": 0, "project": "demo", "case": "iv-02",
            "snapshot": self.item["snapshot"], "patch": {}, "patch_sha256": digest(b"{}"),
            "status": "no_submission",
        }

    def seal(self, submissions):
        assigned = self.root / "assignments.jsonl"
        submitted = self.root / "submissions.jsonl"
        judge.lines(assigned, [self.assignment])
        judge.lines(submitted, submissions)
        seal = {
            "assignments_sha256": digest(assigned.read_bytes()),
            "submissions_sha256": digest(submitted.read_bytes()), "count": 1,
        }
        judge.write(self.root / "seal.json", seal)
        return digest(encode(seal))

    def test_only_existing_exact_js_paths(self):
        for name in ("package.json", "../index.js", "added.js", "/index.js", "Index.js"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                visible.apply_patch(self.files, {name: "change"})
        changed = visible.apply_patch(self.files, {"index.js": "change"})
        self.assertNotEqual(visible.tree_hash(changed), self.item["snapshot"])
        self.assertEqual(self.files["index.js"], b"original")

    def test_modified_snapshot_invalidates_admission(self):
        judge.write(self.root / "index.json", {"schema": "IV/1", "cases": [self.item]})
        work = self.root / "iv-02"
        work.mkdir()
        for name, contents in self.files.items():
            (work / name).write_bytes(contents)
        self.assertEqual(visible.load_cases(self.root), self.cases)
        (work / "index.js").write_bytes(b"drift")
        with self.assertRaises(ValueError):
            visible.load_cases(self.root)

    def test_lost_evidence_is_not_a_pass(self):
        with patch.object(judge, "observe", return_value={"exit": 1}):
            self.assertFalse(judge.measure("iv-02", self.files, [])["accepted"])

    def test_no_hiding_failures_and_strict_types(self):
        with patch.object(judge, "observe", return_value={"values": [True, 1, False]}):
            result = judge.measure("iv-02", self.files, [
                ["boundary", {}, True], ["compatibility", {}, True],
            ], baseline=[2])
        self.assertTrue(result["visible_pass"])
        self.assertFalse(result["accepted"])
        self.assertEqual(result["hidden_failed"], [1, 2])
        self.assertEqual(result["new_failed"], [1])

    def test_unsubmitted_is_a_status(self):
        signature = self.seal([self.submission])
        self.assertEqual(block.verify(self.root, signature, self.cases), [self.submission])

    def test_duplicate_first_submission_rejected(self):
        signature = self.seal([self.submission] * 2)
        with self.assertRaises(ValueError):
            block.verify(self.root, signature, self.cases)

    def test_missing_arm_rejected(self):
        signature = self.seal([{**self.submission, "arm": "b"}])
        with self.assertRaises(ValueError):
            block.verify(self.root, signature, self.cases)

    def test_wrong_patch_hash_rejected(self):
        signature = self.seal([{**self.submission, "status": "submitted", "patch": {"index.js": "x"}}])
        with self.assertRaises(ValueError):
            block.verify(self.root, signature, self.cases)

    def test_changed_seal_or_post_seal_change_rejected(self):
        signature = self.seal([self.submission])
        with self.assertRaises(ValueError):
            block.verify(self.root, digest(b"x"), self.cases)
        with (self.root / "submissions.jsonl").open("ab") as target:
            target.write(b"\n")
        with self.assertRaises(ValueError):
            block.verify(self.root, signature, self.cases)

    def test_reject_out_of_scope_before_evaluation(self):
        invalid = {**self.submission, "status": "submitted", "patch": {"added.js": "bad"}}
        with patch.object(block, "measure") as measure:
            decision = block.adjudicate(self.root, [invalid], self.cases, {}, {})
            measure.assert_not_called()
        self.assertEqual(decision["accepted"], 0)

    def test_scored_result_bound_to_sealed_file_bytes(self):
        edited = {"index.js": "candidate"}
        submitted = {**self.submission, "status": "submitted", "patch": edited,
                     "patch_sha256": digest(encode(edited))}
        signature = self.seal([submitted])
        rows = block.verify(self.root, signature, self.cases)
        with patch.object(block, "measure", return_value={"accepted": True}) as measure:
            decision = block.adjudicate(self.root, rows, self.cases,
                                        {"iv-02": {"tests": []}}, {"baseline": {"iv-02": [0]}})
        measure.assert_called_once_with("iv-02", {**self.files, "index.js": b"candidate"}, [], [0])
        self.assertEqual(decision, {"submitted_or_absent": 1, "accepted": 1})

    def test_container_flags(self):
        for flag in ("--network=none", "--pull=never", "--read-only", "--cap-drop=ALL",
                     "--user=65534:65534", "--security-opt=no-new-privileges"):
            self.assertIn(flag, FLAGS)
        self.assertFalse(any(flag.startswith(("--volume", "--mount", "--privileged")) for flag in FLAGS))

    def test_changed_plan_rejected_before_use(self):
        plan = {"iv-02": {"tests": [[kind, {}, True]
                                    for kind in ("boundary", "compatibility", "regression")]}}
        frozen = {"manifest": judge.manifest(self.cases, plan)}
        target = self.root / "frozen.json"
        judge.write(target, frozen)
        plan["iv-02"]["tests"][0][-1] = False
        with self.assertRaises(ValueError):
            judge.validate_freeze(self.cases, plan, target, digest(encode(frozen)))
