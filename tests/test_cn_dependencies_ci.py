"""Проверки CI на синтетических отчётах Node, временном журнале и двух временных worktree."""
from dataclasses import replace
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from continuum_next import ConflictError, Store
from continuum_next.dependencies import digest
from continuum_next.dependency_ci import NodeReport, ci_signal, node_receipt, report_links, review_reports
from continuum_next.dependency_git import symbol_history

VERSION = "a" * 40


class CiTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        artifact = self.root / "build.js"
        artifact.write_bytes(b"// synthetic bundle")
        self.report = NodeReport(self.root / "node.xml", artifact, 0, "rows-v2", VERSION, "dev")
        self.write()
        self.reference = node_receipt(self.report)

    def write(self, name="reads", result="passed", report=None):
        child = {"passed": "", "failed": '<failure type="testCodeFailure"/>',
                 "unavailable": '<failure type="hookFailed"/>', "skipped": '<skipped type="skipped"/>'}[result]
        counts = dict(tests=1, suites=0, **{"pass": int(result == "passed")},
                      fail=int(result in ("failed", "unavailable")), cancelled=0, skipped=int(result == "skipped"),
                      todo=0, duration_ms=3)
        body = f'<testcase name="{name}">{child}</testcase>'
        footer = "".join(f"<!-- {key} {count} -->" for key, count in counts.items())
        (report or self.report).junit.write_text(f"<testsuites>{body}{footer}</testsuites>", encoding="utf-8")

    def test_receipt_identity_and_non_results(self):
        self.assertEqual(ci_signal(self.reference, self.reference)["edges"][0]["relation"], "support")
        self.write(result="failed")
        failed = node_receipt(replace(self.report, exit_code=1))
        self.assertEqual(ci_signal(failed, self.reference)["edges"][0]["relation"], "contradicts")
        self.assertEqual(ci_signal(dict(failed, status="pending"), self.reference)["issues"], ["no_result:pending"])
        for status in ("skipped", "unavailable"):
            self.write(result=status)
            row = node_receipt(self.report)
            self.assertEqual(ci_signal(row, self.reference), {"issues": ["no_result:" + status], "edges": []})
        self.write(name="another")
        self.assertEqual(ci_signal(node_receipt(self.report), self.reference)["issues"], ["mismatch:suite_sha256"])
        self.write()
        for row, field in ((replace(self.report, conditions="stage"), "environment"),
                           (replace(self.report, commit="b" * 40), "commit"),
                           (replace(self.report, job="renamed"), "job")):
            self.assertEqual(ci_signal(node_receipt(row), self.reference)["issues"], ["mismatch:" + field])
        self.report.artifact.write_bytes(b"// changed")
        self.assertEqual(ci_signal(node_receipt(self.report), self.reference)["issues"], ["mismatch:artifact_sha256"])

    def test_suite_link_is_related_not_claim_support(self):
        tests = dict(schema="cn.test-links/1", issues=[], edges=[dict(
            to=dict(test="reads", path="test.mjs"), scope=dict(version=VERSION, conditions="dev"),
            site=dict(path="test.mjs", line=3))])
        result = report_links(tests, self.reference, self.reference)
        self.assertEqual([e["relation"] for e in result["edges"]], ["support", "related"])
        repeated = dict(self.reference, case_digests=[digest("reads")] * 2)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            report_links(tests, repeated, self.reference)
        tests["edges"][0]["scope"]["conditions"] = "elsewhere"
        with self.assertRaisesRegex(ValueError, "scope"):
            report_links(tests, self.reference, self.reference)

    def test_owner_binding_review_recheck_and_retry(self):
        store = Store(self.root / "temp.db", actor="operator")
        task = store.create_task("CI", "rows", "check", version=VERSION)["id"]
        store.claim_task(task, expected_revision=1)
        store.checkpoint_task(task, "check", "started", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="rows", text="export stable", scope="dev", test="old"),
            dict(kind="claim", id="other", text="other stable", scope="dev", test="other-check")])
        second = replace(self.report, job="other-check", junit=self.root / "other.xml")
        self.write(name="other", report=second)
        rows = [(self.report, self.reference), (second, node_receipt(second))]
        prior = dict(check="rows-v2", source="ci:rows-v2", project_version=VERSION, conditions="dev", claim="rows")
        before = store.audit()["events"]
        initial = review_reports(store, task, rows)
        self.assertNotEqual(initial["candidates"][0]["claims"], ["rows"])
        preview = review_reports(store, task, rows, bindings=[prior])
        self.assertEqual(preview["candidates"][0]["claims"], ["rows"])
        self.assertEqual(preview["candidates"][0]["auto_blocked"], "manual_binding")
        self.assertEqual(len(preview["groups"]), 2)
        self.assertEqual(store.audit()["events"], before)
        save = dict(accept=preview["digest"], groups=[0], result="reviewed", next_step="check")
        with self.assertRaises(ConflictError):
            review_reports(store, task, rows, **save)
        self.write(result="failed")
        with self.assertRaises(ConflictError):
            review_reports(store, task, rows, bindings=[prior], **save)
        self.assertEqual(store.audit()["events"], before)
        self.write()
        accepted = review_reports(store, task, rows, bindings=[prior], **save)
        self.assertTrue(accepted["recorded"])
        self.assertEqual(accepted["selected_groups"], [0])
        self.assertEqual(1, len(accepted["published"]))
        with self.assertRaises(ConflictError):
            review_reports(store, task, rows, bindings=[prior], **save)
        repeated = review_reports(store, task, rows, bindings=[prior])
        self.assertEqual(repeated["skipped"], [{"signal": 0, "reason": "duplicate"}])
        packet = store.handoff(task)
        self.assertEqual([e["claim"] for e in packet["evidence"]], ["rows"])
        self.assertEqual(packet["claims"][0]["test"], "old")
        self.assertEqual(store.audit()["events"], before + 1)


@unittest.skipUnless(shutil.which("git") and importlib.util.find_spec("tree_sitter_javascript")
                     and importlib.util.find_spec("tree_sitter"), "requires Git and ast extra")
class GitTest(unittest.TestCase):
    def test_move_changed_behavior_adjacent_edit_two_checkouts_and_working_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root, other = Path(temp) / "first", Path(temp) / "second"
            root.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")

            def git(*args):
                return subprocess.run(["git", "-c", "user.name=fixture", "-c", "user.email=dev@example.invalid",
                                       "-C", str(root), *args], env=env, stdin=subprocess.DEVNULL,
                                      check=True, timeout=15, capture_output=True).stdout.decode().strip()

            git("init", "-q")
            original = {"reader.mjs": b"export function total(o){return o.units}\n",
                        "tax.mjs": b"export function charge(o){return o.tax}\n",
                        "neighbor.mjs": b"export function attr(o){return o.label}\n"}
            for path, raw in original.items():
                (root / path).write_bytes(raw)
            git("add", ".")
            git("commit", "-qm", "synthetic input")
            base = git("rev-parse", "HEAD")
            git("worktree", "add", "--detach", str(other), base)
            names = [*original, "moved.mjs"]
            first = symbol_history(root, base, names, conditions="local")
            peer = symbol_history(other, base, names, conditions="local")
            self.assertNotEqual(first["scope"]["checkout"], peer["scope"]["checkout"])
            self.assertEqual(first["current"], peer["current"])
            git("mv", "reader.mjs", "moved.mjs")
            (root / "tax.mjs").write_bytes(b"export function discount(o){return o.rebate}\n")
            (root / "neighbor.mjs").write_bytes(b"export function attr(o){return o.color}\n")
            changed = symbol_history(root, base, names, conditions="local")
            self.assertEqual(changed["renames"], {"reader.mjs": "moved.mjs"})
            self.assertEqual({e["to"]["symbol"]: e["reason"] for e in changed["edges"]},
                             {"total": "same_body", "discount": "changed_body_needs_review"})
            self.assertTrue(all(e["relation"] == "related" and not e["auto_eligible"] for e in changed["edges"]))
            (root / "moved.mjs").write_bytes(b"export function total(o){return o.replaced}\n")
            self.assertNotEqual(symbol_history(root, base, names, conditions="local")["digest"], changed["digest"])
            self.assertEqual(symbol_history(other, base, names, conditions="local"), peer)
