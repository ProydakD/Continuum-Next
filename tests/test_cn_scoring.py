"""Независимый R5: целые пары, отказ и провал, неизвестная стоимость, подмена и неполнота."""
import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from experiments import cn_scoring as scoring


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def lines(items):
    return b"".join((json.dumps(item) + "\n").encode() for item in items)


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.manifest = dict(schema="cn.series/1", plan_sha256=scoring.PLAN_SHA256,
                             series="demo", mode="local", level=1, seed=13, model=None, effort=None,
                             projects=["alpha"], steps=2, repeats=1, limits={"calls": 0},
                             arms={"B7": "candidate-v1", "B2": "note-v1"}, unavailable={"B3": "absent"},
                             inputs_sha256="b" * 64)
        self.truth = [
            dict(project="alpha", step=1, correct=["fresh"], stale=["old"], refusal=False),
            dict(project="alpha", step=2, correct=["evidence_missing"], stale=[], refusal=True),
        ]
        row = dict(series="demo", manifest_sha256=sha256(encoded(self.manifest)).hexdigest(),
                   project="alpha", repeat=1, reason="answer", status="ok", first="old", filtered="fresh",
                   final="fresh", step=1, arm="B7", tokens_in=4, tokens_out=2, repeats_unjustified=0,
                   elapsed_ms=30, wait_ms=10, usd=.01)
        self.rows = [
            row,
            row | dict(step=2, first="read", filtered=None, final="evidence_missing",
                       status="timeout", reason="expired", tokens_in=2, elapsed_ms=10),
            row | dict(arm="B2", filtered="old", final="old", tokens_in=6, repeats_unjustified=2),
            row | dict(arm="B2", step=2, first="read", final="evidence_missing", tokens_in=10),
        ]

    def score(self):
        return scoring.score(self.manifest, self.rows, self.truth)

    def test_denominators_first_action_and_timeout_with_plausible_last_output(self):
        result = self.score()
        metrics = result["metrics"]
        self.assertEqual((metrics["assigned"], metrics["unavailable"]), (4, {"B3": "absent"}))
        b7, b2 = (metrics["arms"][arm] for arm in ("B7", "B2"))
        self.assertEqual((b7["quality"], b2["quality"], b7["accuracy"], b2["accuracy"]), (1, 0, .5, .5))
        self.assertEqual((b7["correct_refusals"], b2["correct_refusals"], b7["status"]["timeout"]), (0, 1, 1))
        self.assertEqual([s["stale_rate"] for s in b7["stages"].values()], [1, 0, 0])
        self.assertEqual(b7["stages"]["filtered"]["missing"], 1)
        comparison = metrics["comparisons"]["B2"]
        self.assertEqual(comparison["quality_difference"]["effect"], 1)
        self.assertEqual(comparison["stale_final_reduction"]["effect"], 1)
        self.assertIsNone(comparison["quality_difference"]["ci95"])
        self.assertEqual([row["left"]["reason"] for row in result["pairs"]], ["answer", "expired"])
        self.assertEqual(self.score(), scoring.score(self.manifest, reversed(self.rows), reversed(self.truth)))

    def test_time_and_tokens_include_failures(self):
        self.rows[0].update(manual_edits=2, human_minutes=1.5, storage_bytes=4096)
        self.rows[1].update(manual_edits=0, human_minutes=0, storage_bytes=1024)
        result = self.score()
        costs = result["costs"]
        b7 = costs["arms"]["B7"]
        self.assertEqual(costs["total"]["tokens"], 30)
        self.assertEqual((b7["tokens"]["mean"], b7["tokens"]["per_solved"]), (5, 10))
        self.assertIsNone(costs["arms"]["B2"]["tokens"]["per_solved"])
        self.assertEqual((b7["elapsed_ms"]["median"], b7["elapsed_ms"]["p95"], b7["work_ms"]["mean"]), (20, 30, 10))
        self.assertEqual(b7["manual_edits"]["fraction_assignments_edited"], .5)
        self.assertEqual(b7["storage_bytes"]["peak"], 4096)
        self.assertEqual(b7["human_minutes"]["total"], 1.5)
        self.assertIsNone(costs["total"]["human_minutes"])
        self.assertEqual(result["metrics"]["comparisons"]["B2"]["tokens_reduction"]["effect"], .5)

    def test_null_telemetry_and_zero_control_do_not_create_savings(self):
        self.rows[0]["tokens_in"] = None
        self.rows[2]["repeats_unjustified"] = 0
        self.rows[2]["final"] = "fresh"
        result = self.score()
        for endpoint in ("tokens_reduction", "repeats_reduction", "stale_final_reduction"):
            self.assertIsNone(result["metrics"]["comparisons"]["B2"][endpoint]["effect"])
        self.assertIsNone(result["costs"]["total"]["tokens"])
        b7 = result["costs"]["arms"]["B7"]["tokens"]
        self.assertEqual((b7["unknown"], b7["observed_sum"]), (1, 4))
        self.assertIsNone(b7["total"])

    def test_no_solvable_or_at_risk_task(self):
        self.truth[0].update(refusal=True, stale=[])
        b7 = self.score()["metrics"]["arms"]["B7"]
        self.assertIsNone(b7["quality"])
        self.assertIsNone(b7["stages"]["first"]["stale_rate"])

    def add_project(self, steps=2, repeats=1):
        self.manifest.update(projects=["alpha", "beta"], repeats=repeats, steps=steps)
        digest = sha256(encoded(self.manifest)).hexdigest()
        self.truth = [self.truth[0] | dict(project=p, step=step)
                      for p in self.manifest["projects"] for step in range(1, steps + 1)]
        self.rows = [
            self.rows[0] | dict(project=t["project"], step=t["step"], repeat=repeat, manifest_sha256=digest, arm=arm,
                                final="fresh" if (t["project"] == "alpha") == (arm == "B7") else "old")
            for t in self.truth for repeat in range(1, repeats + 1) for arm in self.manifest["arms"]
        ]

    def test_resample_projects_not_inner_steps_or_repeated_runs(self):
        self.add_project(steps=100, repeats=3)
        metrics = self.score()["metrics"]
        self.assertEqual(metrics["assigned"], 1200)
        self.assertEqual(set(metrics["slices"]), {"1-20", "1-50", "1-100", "21-50", "51-100"})
        self.assertEqual(metrics["slices"]["21-50"]["B7"]["assigned"], 180)
        comparison = metrics["comparisons"]["B2"]
        quality = comparison["quality_difference"]
        self.assertEqual((quality["effect"], quality["draws"], quality["ci95"]), (0, 10000, [-1, 1]))
        self.assertEqual(quality["ci_family95"], [-1, 1])
        stale = comparison["stale_final_reduction"]
        self.assertGreater(stale["undefined_draws"], 0)
        self.assertIsNone(stale["ci95"])

    def test_related_fixture_variants_are_not_independent_projects(self):
        self.add_project(steps=1)
        self.manifest["project_clusters"] = {"alpha": "template"}
        with self.assertRaisesRegex(ValueError, "project_clusters"):
            self.score()
        self.manifest["project_clusters"]["beta"] = "template"
        for row in self.rows:
            row["manifest_sha256"] = sha256(encoded(self.manifest)).hexdigest()
        metrics = self.score()["metrics"]
        self.assertEqual((metrics["projects"], metrics["bootstrap"]["clusters"]), (2, 1))
        self.assertIsNone(metrics["comparisons"]["B2"]["quality_difference"]["ci95"])

    def test_micro_macro_typed_edges_with_coordinates(self):
        self.add_project(steps=1)
        for t in self.truth:
            t["edges"] = ["read:a:dev"] if t["project"] == "alpha" else ["read:b:dev", "read:c:dev"]
        for row in self.rows:
            row["edges"] = ["read:a:dev"] if row["project"] == "alpha" else ["read:b:prod"]
        edges = self.score()["metrics"]["arms"]["B7"]["edges"]
        self.assertEqual((edges["micro"]["tp"], edges["micro"]["fp"], edges["micro"]["fn"]), (1, 1, 2))
        self.assertEqual(edges["micro"]["recall"], 1 / 3)
        self.assertEqual(edges["micro"]["f1"], .4)
        self.assertEqual(edges["macro"]["recall"], .5)
        self.assertEqual(edges["errors"][0]["fp"], ["read:b:prod"])
        self.assertEqual(edges["errors"][0]["project"], "beta")

    def test_no_macro_precision_claim_if_one_project_has_no_proposed_edges(self):
        self.add_project(steps=1)
        for t in self.truth:
            t["edges"] = ["read:a:dev"]
        for row in self.rows:
            row["edges"] = ["read:a:dev"] if row["project"] == "alpha" else []
        macro = self.score()["metrics"]["arms"]["B7"]["edges"]["macro"]
        self.assertIsNone(macro["precision"])
        self.assertEqual((macro["precision_undefined"], macro["precision_mean_defined"]), (1, 1))
        self.rows[0]["edges"].append("read:a:dev")
        with self.assertRaisesRegex(ValueError, "duplicate edges"):
            self.score()

    def test_partial_duplicate_unavailable_and_wrong_pair_fail(self):
        for rows in (self.rows[:-1], self.rows + [self.rows[0]], self.rows[1:] + [self.rows[2]],
                     self.rows[1:] + [self.rows[0] | {"arm": "B3"}]):
            with self.assertRaises(ValueError):
                scoring.score(self.manifest, rows, self.truth)

    def test_changed_versions_and_invalid_observations(self):
        for changes in (dict(manifest_sha256="f" * 64), dict(series="elsewhere"), dict(model="new"),
                        dict(adapter_version="changed"), dict(inputs_sha256="a" * 64), dict(level=True),
                        dict(project="other"), dict(step=True), dict(step=3), dict(repeat=0), dict(reason=" "),
                        dict(status="unavailable"), dict(tokens_in=-1), dict(tokens_out=2.0), dict(wait_ms=31),
                        dict(usd=float("nan")), dict(repeats_unjustified=False), dict(final=[]), dict(edges=[])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                scoring.score(self.manifest, [self.rows[0] | changes, *self.rows[1:]], self.truth)
        for key in self.rows[0]:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                scoring.score(self.manifest, [{k: v for k, v in self.rows[0].items() if k != key}, *self.rows[1:]],
                              self.truth)

    def test_invalid_or_drifting_manifest(self):
        for changes in (dict(projects=["alpha", "alpha"]), dict(steps=0), dict(repeats=True),
                        dict(unavailable={"B7": "exclusion"}), dict(plan_sha256="c" * 64),
                        dict(level=2), dict(seed=17), dict(inputs_sha256=""), dict(limits={})):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                scoring.score(self.manifest | changes, self.rows, self.truth)

    def test_incomplete_duplicate_or_contradictory_truth(self):
        for truth in (self.truth[:-1], self.truth + self.truth, [self.truth[0], self.truth[0]]):
            with self.assertRaises(ValueError):
                scoring.score(self.manifest, self.rows, truth)
        for changes in (dict(correct=[]), dict(stale=["fresh"]), dict(correct=["x", "x"]),
                        dict(refusal=1), dict(edges=[])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                scoring.score(self.manifest, self.rows, [self.truth[0] | changes, self.truth[1]])

    def test_cli_gzip_direct_replay_and_rejection_without_overwriting_previous_outputs(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            truth = folder / "judge.gz"
            truth.write_bytes(gzip.compress(lines(self.truth)))
            (folder / "manifest.json").write_bytes(encoded(self.manifest))
            trials = folder / "trials.jsonl.gz"
            trials.write_bytes(gzip.compress(lines(self.rows)))
            command = [sys.executable, "-B", "-m", "experiments.cn_scoring", work, "--truth", str(truth), "--gzip"]
            run = subprocess.run(command, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            result_file = folder / "metrics.json"
            original = result_file.read_bytes()
            self.assertEqual(json.loads(original), scoring.evaluate(folder, truth)["metrics"])
            self.assertEqual(len(gzip.decompress((folder / "pairs.jsonl.gz").read_bytes()).splitlines()), 2)
            with self.assertRaisesRegex(ValueError, "truth digest"):
                scoring.evaluate(folder, truth, truth_sha256="a" * 64)
            trials.write_bytes(gzip.compress(lines(self.rows[:-1])))
            failed = subprocess.run(command, capture_output=True)
            self.assertEqual(failed.returncode, 2)
            self.assertIn(b"incomplete series", failed.stderr)
            self.assertEqual(result_file.read_bytes(), original)

    def test_raw_hash_and_duplicate_json_keys(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            truth = folder / "truth.jsonl"
            truth.write_bytes(lines(self.truth))
            (folder / "manifest.json").write_bytes(encoded(self.manifest))
            trials = folder / "trials.jsonl"
            trials.write_bytes(lines(self.rows))
            self.assertEqual(scoring.evaluate(folder, truth)["metrics"]["assigned"], 4)
            with self.assertRaisesRegex(ValueError, "manifest digest"):
                scoring.evaluate(folder, truth, manifest_sha256="e" * 64)
            trials.write_bytes(lines(self.rows).replace(b'"usd": 0.01', b'"usd": 1e500', 1))
            with self.assertRaisesRegex(ValueError, "non-finite"):
                scoring.evaluate(folder, truth)
            trials.write_bytes(lines(self.rows).replace(b'{"series":', b'{"series":"other","series":', 1))
            with self.assertRaisesRegex(ValueError, "duplicate JSON"):
                scoring.evaluate(folder, truth)
            trials.write_bytes(lines(self.rows))
            (folder / "manifest.json").write_bytes(encoded(self.manifest) + b" ")
            with self.assertRaisesRegex(ValueError, "manifest mismatch"):
                scoring.evaluate(folder, truth)
