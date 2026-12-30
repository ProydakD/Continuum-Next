import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from continuum_next import Store

ROOT = Path(__file__).resolve().parents[1]


class SuggestCLI(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store = Store(self.root / "example.db", actor="user")
        self.key = self.store.create_task("Экспорт", "Проверка", "Запуск", version="v1")["id"]
        self.store.claim_task(self.key, expected_revision=1)

    def run_cli(self, *args, actor="user", code=0, stdin=None):
        cmd = [sys.executable, "-B", "-m", "continuum_next", "--db", str(self.store.path),
               "--actor", actor, "--json", *args]
        result = subprocess.run(cmd, input=stdin, capture_output=True, timeout=20, cwd=ROOT)
        error = result.stderr.decode("utf-8")
        self.assertEqual(result.returncode, code, error)
        self.assertNotIn("Traceback", error)
        if code:
            return error
        self.assertEqual(error, "")
        return json.loads(result.stdout)

    def test_exit_code_is_bound_to_the_accepted_report(self):
        row = dict(check="unit", output="1 passed", exit_code=2, source="ci", conditions="linux", seconds=1, cost=0)
        report = json.dumps([row]).encode()
        preview = self.run_cli("suggest", self.key, "--signals", "-", stdin=report)
        self.assertEqual(preview["candidates"][0]["type"], "attempt")
        save = ["save", self.key, "--rev", "2", "--next", "Retry", "--result", "Stopped",
                "--signals", "-", "--accept", preview["digest"]]
        self.run_cli(*save, stdin=json.dumps([dict(row, exit_code=3)]).encode(), code=3)
        self.assertEqual(self.store.audit()["events"], 2)
        self.assertTrue(self.run_cli(*save, stdin=report)["recorded"])
        self.run_cli(*save, stdin=report, code=3)
        self.assertEqual(len(self.store.handoff(self.key)["attempts"]), 1)

    def test_examples_manual_and_conflicts(self):
        path = ROOT / "examples/suggestions.json"
        preview = self.run_cli("suggest", self.key, "--signals", "-", stdin=path.read_bytes())
        save = ["save", self.key, "--rev", "2", "--next", "Дальше", "--result", "Проверено"]
        self.assertEqual(preview, self.run_cli(*save, "--signals", str(path)))
        self.assertEqual([x["type"] for x in preview["candidates"]],
                         ["test", "counterexample", "attempt", "dependency"])
        self.assertEqual([x["reason"] for x in preview["skipped"]], ["duplicate", "no_final_summary"])
        self.run_cli(*save, "--accept", preview["digest"], code=2)
        self.run_cli(*save, "--signals", str(path), "--entries", str(path), code=2)
        self.run_cli(*save, "--signals", str(path), "--attach", "foo=missing", code=2)
        self.run_cli(*save, "--signals", str(path), "--accept", "wrong", code=3)
        self.assertEqual(self.store.audit()["events"], 2)
        approved = self.run_cli(*save, "--signals", str(path), "--accept", preview["digest"])
        self.assertTrue(approved["recorded"])
        self.assertEqual(approved["task"]["status"], "open")
        self.assertEqual(approved["task"]["revision"], 3)
        packet = self.store.handoff(self.key)
        self.assertEqual(len(packet["attempts"]), 1)
        self.assertEqual(packet["claims"][2]["requires"], [packet["claims"][0]["id"]])
        self.run_cli(*save, "--signals", str(path), "--accept", preview["digest"], code=3)

    def test_accept_whole_group_retains_original_dependency_order(self):
        path = str(ROOT / "examples/suggestions.json")
        preview = self.run_cli("suggest", self.key, "--signals", path)
        self.assertEqual(preview["groups"], [{"id": 0, "signals": [0, 3, 4]}, {"id": 2, "signals": [2]}])
        cmd = ["save", self.key, "--rev", "2", "--next", "Дальше", "--result", "Проверено", "--group", "0"]
        self.run_cli(*cmd, code=2)
        self.run_cli(*cmd, "--signals", path, code=2)
        self.run_cli(*cmd, "--signals", path, "--auto-type", "test", code=2)
        self.assertEqual(self.store.audit()["events"], 2)
        saved = self.run_cli(*cmd, "--signals", path, "--accept", preview["digest"])
        packet = self.store.handoff(self.key)
        self.assertEqual(saved["selected_groups"], [0])
        self.assertEqual(len(packet["attempts"]), 1)
        parent, child = packet["claims"]
        self.assertEqual(child["requires"], [parent["id"]])
        self.assertNotIn("latency_ms", str(packet))

    def test_auto_types_read_original_bytes(self):
        path = "examples/suggestions-auto.json"
        self.run_cli("save", self.key, "--rev", "2", "--next", "review", "--result", "imported",
                     "--attach", f"run={path}", "--entries", "examples/suggestions-receipt.json")
        self.run_cli("claim", self.key, "--rev", "3", actor="reviewer")
        self.run_cli("check-file", self.key, "run", path, "--record", "--conditions", "linux",
                     "--rev", "4", actor="reviewer")
        result = self.run_cli("save", self.key, "--rev", "5", "--next", "inspect", "--result", "test",
                              "--signals", path, "--auto-type", "test", actor="reviewer")
        self.assertTrue(result["recorded"])
        self.assertEqual(len(result["published"]), 1)
        self.assertEqual([c["state"] for c in self.store.handoff(self.key)["claims"]],
                         ["supported", "supported", "proposed"])

    def test_watch_job_reports_manual_only(self):
        commit = "1" * 40
        specs = []
        for index, status in enumerate(("passed", "failed", "unavailable", "outdated", "wrong_environment")):
            name, path = f"suite-{index}", f"result-{index}.json"
            specs.append({"kind": "test", "source": f"ci:{index}", "conditions": "linux", "job": name,
                          "path": path, "commit": commit})
            report = {"kind": "test", "job": name, "status": status, "commit": commit, "environment": "linux"}
            if status == "outdated":
                report.update(commit="2" * 40, status="passed")
            elif status == "wrong_environment":
                report.update(environment="mac", status="passed")
            (self.root / path).write_text(json.dumps(report), encoding="utf-8")
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"workspace": "lab", "sources": specs}), encoding="utf-8")
        watch = ["--watch", str(manifest)]
        self.run_cli("suggest", self.key, "--from-watch", code=2)
        preview = self.run_cli(*watch, "suggest", self.key, "--from-watch")
        self.assertEqual([c["type"] for c in preview["candidates"]], ["test", "counterexample"])
        self.assertFalse(any(c["auto_eligible"] for c in preview["candidates"]))
        self.assertEqual([s["reason"] for s in preview["skipped"]],
                         ["watch_unavailable", "watch_outdated", "watch_wrong_environment"])
        first = preview["candidates"][0]["entries"][-1]
        self.assertEqual((first["source"], first["conditions"], first["version"]), ("ci:0", "linux", commit))
        save = [*watch, "save", self.key, "--rev", "2", "--next", "review", "--result", "CI", "--from-watch"]
        self.run_cli(*save, "--auto-type", "test", code=2)
        (self.root / "result-0.json").write_text("{}", encoding="utf-8")
        self.run_cli(*save, "--accept", preview["digest"], code=3)
        self.assertEqual(self.store.audit()["events"], 2)

    def test_watch_matrix_keeps_both_environments_regardless_of_order(self):
        manifest = self.root / "watch.json"
        watch = ["--watch", str(manifest)]
        specs = []
        commit = "b" * 40
        for env, status in (("linux", "passed"), ("windows", "failed")):
            path = self.root / f"{env}.json"
            specs.append({"kind": "test", "source": "ci:verify", "conditions": env,
                          "job": "verify", "path": path.name, "commit": commit})
            report = {"kind": "test", "job": "verify", "status": status, "commit": commit, "environment": env}
            path.write_text(json.dumps(report), encoding="utf-8")
        for order in (specs, specs[::-1]):
            manifest.write_text(json.dumps({"workspace": "lab", "sources": order}), encoding="utf-8")
            preview = self.run_cli(*watch, "suggest", self.key, "--from-watch")
            self.assertEqual(preview["skipped"], [])
            candidates = {c["conditions"]: c for c in preview["candidates"]}
            self.assertEqual({k: c["type"] for k, c in candidates.items()},
                             {"linux": "test", "windows": "counterexample"})
            self.assertFalse(any(c["auto_eligible"] for c in candidates.values()))
            self.assertNotEqual(candidates["linux"]["claims"], candidates["windows"]["claims"])
        self.run_cli(*watch, "save", self.key, "--rev", "2", "--next", "review", "--result", "CI",
                     "--from-watch", "--accept", preview["digest"])
        claims = self.store.handoff(self.key)["claims"]
        self.assertEqual({c["scope"]: c["state"] for c in claims}, {"linux": "supported", "windows": "contested"})
        again = self.run_cli(*watch, "suggest", self.key, "--from-watch")
        self.assertEqual([s["reason"] for s in again["skipped"]], ["duplicate", "duplicate"])
