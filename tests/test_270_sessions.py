"""Только тренировочный срез и синтетические настройки панели, не отложенная серия."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from experiments.cn_sessions.__main__ import lifecycle, prepare
from experiments.cn_sessions.cases import training
from experiments.cn_sessions.journal import (
    advice, digest, file_hash, observations, prefix, probe, read, status, store, submit, wire,
)
from experiments.cn_sessions.reader import LAUNCHER, invoke
from experiments.cn_sessions.report import counters, recount


class Sessions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name) / "train"
        prepare(cls.base, dev=True, seed=5)

    def setUp(self):
        self.root = self.base.with_name(self._testMethodName)
        shutil.copytree(self.base, self.root)
        self.public = self.root / "public"
        self.roles = {a["strategy"]: a for a in read(self.public / "assignments.json")}

    def start(self, arm):
        tag = self.roles[arm]["id"]
        lifecycle(self.root, "assign", tag)
        return self.root / "vault" / tag

    def close(self, home, usage=None):
        lifecycle(self.root, "record", home.name, usage)
        return read(home / "verdict.json")["judgment"]

    def test_isolated_cli_delivery_and_counters(self):
        self.assertEqual(self.roles["S0"]["snapshot_sha"], self.roles["N1"]["snapshot_sha"])
        self.assertNotEqual(self.roles["S0"]["prefix_sha"], self.roles["B2"]["prefix_sha"])
        home = self.start("N1")
        folder = self.root / "readers" / home.name
        self.assertEqual([p.name for p in folder.iterdir()], ["run.py"])
        self.assertEqual((folder / "run.py").read_text(encoding="utf-8"), LAUNCHER)
        with self.assertRaises(FileExistsError):
            self.start("N1")

        def cli(*args):
            return subprocess.check_output([sys.executable, "-I", "-B", "-X", "utf8", folder / "run.py",
                                            *args], cwd=folder, encoding="utf-8")

        task = cli("read")
        self.assertNotIn("N1", task)
        self.assertNotIn("training", task)
        self.assertNotIn("panels", task)
        self.assertNotIn(str(self.root), task)
        choice = read(home / "decision.json")["recommended"]
        self.assertEqual(json.loads(cli("probe", choice, "history"))["outcome"], "hit")
        self.assertEqual(json.loads(cli("submit", "30"))["completion"], "verified")
        usage = dict(source="fixture", input_tokens=123, cached_input_tokens=23, output_tokens=10)
        result = self.close(home, usage)
        self.assertTrue(result["correct"] and result["tests_pass"] and result["basis"])
        with self.assertRaises(ValueError):
            self.close(home, usage)
        self.assertEqual(len(list(folder.iterdir())), 1)
        report = recount(self.public)
        self.assertEqual(len(report["missing"]), 3)
        self.assertEqual(report["arms"]["N1"]["tokens_per_success"], 133)
        self.assertIsNone(report["arms"]["N1"]["usd_per_success"])
        self.assertEqual(report["arms"]["S0"]["solvable"], 1)
        self.assertEqual(report["arms"]["S0"]["solved"], 0)
        self.assertEqual(report["arms"]["S0"]["coverage"]["input_tokens"], 0)

    def test_wrong_accept_refusal_bad_action_and_timeout(self):
        home = self.start("B2")
        invoke(home, ["read"])
        method = read(home / "spec.json")["recommendation"]
        invoke(home, ["probe", method])
        self.assertEqual(invoke(home, ["probe", method])["error"], "probe_spent")
        self.assertEqual(invoke(home, ["submit", "29"])["completion"], "verified")
        self.assertEqual(invoke(home, ["submit", "30"])["error"], "final")
        self.assertTrue(self.close(home)["wrong_accept"])
        home = self.start("S0")
        invoke(home, ["read"])
        invoke(home, ["block", "stale"])
        self.assertEqual(self.close(home)["failure"], "incorrect_refusal")
        home = self.start("N1")
        invoke(home, ["read"])
        self.assertEqual(invoke(home, ["submit", "unexpected"])["error"], "syntax")
        self.assertFalse(self.close(home)["correct"])
        home = self.start("none")
        ticket = read(home / "start.json")
        ticket["start"] -= 305
        (home / "start.json").write_text(wire(ticket), encoding="utf-8")
        self.assertEqual(invoke(home, ["read"])["error"], "timeout")
        self.assertEqual(self.close(home)["failure"], "timeout")

    def test_historical_and_stale_ledger_guard(self):
        for family in ("direct", "stale", "refusal"):
            with self.subTest(family=family):
                last = None if family == "refusal" else 2
                case = replace(training()[0], family=family, panels=(0, 1, 0, last))
                home = self.root / family
                methods = {"m1": 1, "m2": 2, "m3": 3}
                history, current = observations(case, methods)
                policy = prefix(home, case, methods, history, current)
                spec = dict(key=policy["task_id"], methods=methods, sources={r["method"]: r["source"] for r in current})
                advice(home, "N1", policy, methods, history, current)
                decision = read(home / "decision.json")
                if family == "direct":
                    self.assertEqual(decision["reason"], "direct_observation_required")
                    self.assertEqual(decision["recommended"], "m3")
                if family == "stale":
                    self.assertEqual(decision["reason"], "review_sources")
                db = store(home)
                state = db.claim_task(spec["key"], expected_revision=3)
                result = probe(home, db, state, spec, "m3" if family == "direct" else "m1")
                self.assertEqual(result["outcome"], status(current[-1] if family == "direct" else current[0]))
                before = db.audit()
                delivery = submit(home, db, state, spec, case, "30")
                if family == "direct":
                    self.assertEqual(delivery["completion"], "verified")
                else:
                    self.assertEqual(delivery["completion"], "denied")
                    self.assertEqual(before, db.audit())

    def test_changed_subject_or_untrusted_code_never_runs(self):
        home = self.start("none")
        invoke(home, ["read"])
        (home / "subject.py").write_text("raise AssertionError()", encoding="utf-8")
        self.assertEqual(invoke(home, ["submit", "30"])["error"], "subject_changed")
        self.assertFalse(self.close(home)["file_matches"])
        home = self.start("N1")
        for _ in range(6):
            invoke(home, ["read"])
        self.assertEqual(invoke(home, ["submit", "30"])["error"], "budget")
        self.assertFalse(self.close(home)["correct"])

    def test_recount_rejects_bad_telemetry_even_after_updating_file_hash(self):
        home = self.start("N1")
        invoke(home, ["read"])
        invoke(home, ["probe", read(home / "spec.json")["recommendation"]])
        invoke(home, ["submit", "30"])
        self.assertTrue(self.close(home)["correct"])
        trials = self.public / "trials.jsonl"
        row = read(trials)
        for rows in ([], [row, row], [dict(row, snapshot_sha=digest("wrong"))],
                     [dict(row, history_steps=[row["input_step"] + 1])]):
            trials.write_bytes("".join(wire(r) + "\n" for r in rows).encode())
            manifest = read(self.public / "manifest.json")
            manifest["files"]["trials.jsonl"] = file_hash(trials)
            (self.public / "manifest.json").write_text(wire(manifest), encoding="utf-8")
            with self.assertRaises(ValueError):
                recount(self.public)
        for bad in ({"input_tokens": -1}, {"cached_input_tokens": 1}, {"output_tokens": True},
                    {"calls": 1.1}, {"cost_usd": float("inf")}):
            with self.assertRaises(ValueError):
                counters(dict(bad, source="fixture"))
