"""Сквозной путь, атомарность принятия и повторная проверка в независимых процессах."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store
from continuum_next.contracts import MANIFEST, accept, preview
from continuum_next.ledger import canonical
from experiments import cn_delivery, cn_panel
from test_cn_delivery import proof, snapshot, TARGET


class DeliveryProcesses(unittest.TestCase):
    def test_return_needs_new_evidence(self):
        with tempfile.TemporaryDirectory() as work:
            result = cn_delivery.run(Path(work))
        self.assertEqual((result["applied"], result["repeat"], result["restoration"]),
                         ("applied", "repeated", "applied"))
        self.assertIn("revision", result["stale_confirmation"])
        self.assertIn("unresolved conclusions", result["rejected_old"])
        self.assertNotEqual(result["old_digest"], result["new_digest"])
        self.assertEqual(result["historical"][0]["state"], "supported")
        self.assertEqual(result["completion"], "verified")
        states = [h["response"] for h in result["history"]]
        self.assertEqual([(h["decisions"] + h["warnings"])[0]["action"] for h in states],
                         ["use", "recheck", "recheck", "recheck", "use"])
        self.assertNotIn("count=17", canonical(states[1:4]))
        self.assertEqual([e["id"] for e in states[-1]["decisions"][0]["basis"]], ["fresh"])
        self.assertEqual([e[1] for e in result["events"]], ["created", "claimed", "checkpointed",
                                                             "source_reviewed", "source_reviewed", "claimed", "completed"])

    def test_cli_delivery_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = [sys.executable, "-B", "-m", "continuum_next", "--db", str(Path(tmp) / "new.db"),
                    "--actor", "tester", "--json"]
            key = json.loads(subprocess.check_output([*args, "new", "result", "--objective", "work",
                "--next", "test", "--version", "v1", "--require-conclusion", "done", "--allow-unverified"]))["id"]
            subprocess.check_output([*args, "claim", key, "--rev", "1"])
            finish = [*args, "finish", key, "--rev", "2", "--result", "reported", "--conditions", "local"]
            refused = subprocess.run(finish, capture_output=True)
            self.assertEqual(refused.returncode, 3)
            self.assertIn(b"missing required", refused.stderr)
            explicit = json.loads(subprocess.check_output([*finish, "--unverified"]))
            self.assertEqual(explicit["completion"], "unverified")


@unittest.skipUnless(all(importlib.util.find_spec(m) for m in (
    "tree_sitter", "tree_sitter_javascript", "tree_sitter_typescript")), "optional ast extra")
class Contracts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.targets = cn_panel.sample(self.root)
        self.db = self.root / "trial.db"
        self.path = self.root / "openapi.json"
        self.module = self.root / "src/count.mjs"
        self.manifest = self.root / MANIFEST

    def register(self, report):
        return accept(self.root, self.targets, db_path=self.db, digest=report["digest"])

    def test_session_after_change_and_incomplete_document(self):
        original = cn_panel.register(self.root, self.targets)
        self.assertEqual(original["initial"]["count"]["action"], "use")
        self.module.write_text("export function read(item) { return item.total; }", encoding="utf-8")
        client = Store(self.db, watch=self.manifest)
        self.assertFalse(client.select(original["accepted"]["tasks"]["count"], ["client"], **TARGET)["included"])
        cases = cn_panel.demo()
        self.assertEqual([(row["action"], row["finish"], row["recorded"]) for row in cases],
                         [("use", "accepted", True), ("recheck", "blocked_basis", False),
                          ("recheck", "blocked_basis", False)])

    def test_preview_stale_source_or_checkout_no_events_no_profile(self):
        before = set(self.root.rglob("*"))
        report = preview(self.root, self.targets)
        self.assertTrue(report["ready"])
        self.assertEqual(set(self.root.rglob("*")), before)
        self.path.write_bytes(self.path.read_bytes() + b" ")
        with self.assertRaises(ConflictError):
            self.register(report)
        with tempfile.TemporaryDirectory() as other:
            targets = cn_panel.sample(Path(other))
            with self.assertRaises(ConflictError):
                accept(Path(other), targets, db_path=self.db, digest=report["digest"])
        self.assertFalse(self.db.exists())
        self.assertFalse(self.manifest.exists())

    def test_repeat_and_profile_preservation(self):
        proposal = preview(self.root, self.targets)
        first = self.register(proposal)
        before = snapshot(self.db)
        self.assertEqual(self.register(proposal), first)
        self.assertEqual(snapshot(self.db), before)
        self.manifest.write_bytes(b"manual")
        with self.assertRaisesRegex(ConflictError, "existing profile"):
            self.register(proposal)
        self.assertEqual(self.manifest.read_bytes(), b"manual")
        self.assertEqual(snapshot(self.db), before)

    def test_hash_of_a_different_projection_is_not_a_new_analysis(self):
        key = self.register(preview(self.root, self.targets))["tasks"]["count"]
        client = Store(self.db, watch=self.manifest)
        client.claim_task(key, expected_revision=3)
        self.module.write_text("export function read(item) { return item.total; }", encoding="utf-8")
        before = snapshot(self.db)
        fresh = proof("client", source="src/count.mjs", value=self.module.read_bytes())
        with self.assertRaisesRegex(ConflictError, "projection_changed"):
            client.finish_task(key, "same claim", expected_revision=4, entries=[fresh],
                               conclusions=["client"], **TARGET)
        self.assertEqual(snapshot(self.db), before)

    def test_old_analyzer_output_cannot_be_applied_after_algorithm_change(self):
        with patch("continuum_next.dependencies.ALGORITHM", "cn.esm/1"):
            key = self.register(preview(self.root, self.targets))["tasks"]["count"]
        client = Store(self.db, watch=self.manifest)
        client.claim_task(key, expected_revision=3)
        before = snapshot(self.db)
        self.assertFalse(client.select(key, ["client"], **TARGET)["included"])
        with self.assertRaisesRegex(ConflictError, "projection_algorithm_changed"):
            client.finish_task(key, "old projection", expected_revision=4, conclusions=["client"], **TARGET)
        self.assertEqual(snapshot(self.db), before)

    def test_all_or_none_when_file_changes_inside_accept(self):
        report = preview(self.root, self.targets)
        db = Store(self.db)
        before = snapshot(self.db)
        real = Store._append

        def race(*args, **kwargs):
            result = real(*args, **kwargs)
            self.path.write_bytes(b"{}")
            return result
        with patch.object(Store, "_append", race), self.assertRaisesRegex(ConflictError, "snapshot"):
            self.register(report)
        self.assertEqual(snapshot(self.db), before)
        self.assertEqual(db.status()["events"], 0)

    def test_incomplete_or_ambiguous_code_is_not_a_fact(self):
        for code in ("export const read = item => item[key];",
                     "import {get} from './helper'; export function read(row){return get(row)}"):
            (self.root / "src/helper.ts").write_text("export function get(r){return r.units}", encoding="utf-8")
            self.module.write_text(code, encoding="utf-8")
            report = preview(self.root, self.targets)
            self.assertFalse(report["ready"], report)
            with self.assertRaises(ConflictError):
                self.register(report)
            self.assertFalse(self.db.exists())

    def test_cli_and_python_match(self):
        targets = self.root / "targets.json"
        targets.write_text(canonical(self.targets), encoding="utf-8")
        cmd = [sys.executable, "-B", "-m", "continuum_next", "--db", str(self.db), "--json", "--actor",
               "operator", "contracts", str(self.root), "--targets", str(targets),
               "--version", "v1", "--conditions", "local"]
        output = json.loads(subprocess.check_output(cmd))
        self.assertEqual(output, preview(self.root, self.targets))
        self.assertFalse(self.db.exists())
        result = json.loads(subprocess.check_output([*cmd, "--confirm", output["digest"]]))
        self.assertEqual(result, self.register(output))
