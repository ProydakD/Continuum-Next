"""Неизвестная версия проекта в сохранённых измерениях и текущей цели."""
import asyncio
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import importlib.util
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest

from continuum_next import ConflictError, Store, cli
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from continuum_next.watch import Watch


UNKNOWN = "git:unresolved"


def claim(key, **fields):
    return dict(kind="claim", id=key, text="hidden decision " + key, **fields)


def proof(key, project=UNKNOWN, *, source=None, version="meter-7"):
    source = source or "sensor." + key
    row = dict(kind="evidence", id="sample." + source, claim=key, source=source,
               stance="supports", text="hidden reading " + source, conditions="prod", version=version)
    if project is not None:
        row["project_version"] = project
    return row


class UnknownVersion(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.store = Store(self.root / "journal.db", actor="tester")

    def prepare(self, *entries, version=None):
        workspace = self.store.scope or "lab"
        task = self.store.create_task("Latency", "Check", "Inspect", workspace, version=version)["id"]
        self.store.claim_task(task, workspace, expected_revision=1)
        self.store.checkpoint_task(task, "Inspect", "Saved", workspace, expected_revision=2,
                                   release=False, entries=list(entries))
        return task

    def assert_blocked(self, task, ids, version=None, reason="version_unknown"):
        workspace = self.store.scope or "lab"
        before = self.store.audit(workspace)
        opts = dict(workspace=workspace, version=version, strict=True, conditions="prod")
        selected = self.store.select(task, ids, joint=True, **opts)
        self.assertFalse(selected["joint"]["usable"])
        self.assertEqual((selected["included"], selected["basis"]), ([], []))
        self.assertEqual([row["reason"] for row in selected["excluded"]], [reason] * len(ids))
        ctx = self.store.context(task_id=task, for_use=True, require_origin=True, **opts)
        self.assertEqual(ctx, self.store.context(task_id=task, for_use=True, require_origin=True,
                                                 full_scan=True, **opts))
        rows = ctx["matches"][0]["claims"]
        self.assertCountEqual([row["id"] for row in rows], ids)
        for row in rows:
            self.assertEqual(row["action"], "recheck")
            self.assertIn(reason, row["reasons"])
        brief = self.store.brief(task, **opts)
        self.assertFalse(brief["decisions"])
        self.assertNotIn("hidden", canonical([selected, ctx, brief]))
        with self.assertRaisesRegex(ConflictError, reason):
            self.store.finish_task(task, "Complete", conclusions=ids, expected_revision=3, **opts)
        self.assertEqual(before, self.store.audit(workspace))

    def test_implicit_and_explicit_targets_reject_unknown_project(self):
        task = self.prepare(claim("a"), proof("a"), claim("b"), proof("b"))
        for target in (None, UNKNOWN, "v2"):
            with self.subTest(target=target):
                self.assert_blocked(task, ["a", "b"], target)
        self.assertIn("hidden decision", canonical(self.store.handoff(task, revision=3)))

    def test_no_fallback_to_task_or_meter_for_an_unknown_measurement(self):
        self.assert_blocked(self.prepare(claim("a"), proof("a"), version="v2"), ["a"])
        self.assert_blocked(self.prepare(claim("a"), proof("a", None)), ["a"], "meter-7")
        task = self.prepare(claim("a"), proof("a", "v2"))
        self.assert_blocked(task, ["a"], "meter-7", "version_different")
        self.assertEqual(self.store.select(task, ["a"], joint=True)["joint"]["target"]["version"], "v2")

    def test_strict_read_does_not_fill_in_missing_conditions(self):
        sample = proof("a", "v2")
        del sample["conditions"]
        self.assert_blocked(self.prepare(claim("a"), sample), ["a"], "v2", "conditions_unknown")

    def test_task_marker_as_target_and_as_inherited_measurement(self):
        inherited = self.prepare(claim("a"), proof("a", None), version=UNKNOWN)
        self.assert_blocked(inherited, ["a"], "v2")
        task = self.prepare(claim("a"), proof("a", "v2"), version=UNKNOWN)
        self.assert_blocked(task, ["a"])
        self.assertTrue(self.store.select(task, ["a"], joint=True, version="v2")["joint"]["usable"])

    def test_unborn_head_cannot_fall_back_to_a_recorded_version(self):
        git = self.root / ".git"
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
        project = resolve_project(self.root, self.root / "home")
        self.store = ProjectStore(project, actor="tester")
        task = self.prepare(claim("a"), proof("a", None), version="v2")
        self.assert_blocked(task, ["a"])
        live = self.store.select(task, ["a"], project.workspace, joint=True, version="v2")
        self.assertTrue(live["joint"]["usable"])

    def test_valid_alternative_is_the_only_active_prerequisite(self):
        task = self.prepare(claim("a"), proof("a"), proof("a", "v2", source="backup"),
                            claim("b", requires=["a"]), proof("b", "v2", version="meter-3"))
        joint = self.store.select(task, ["b"], joint=True)
        self.assertEqual(joint["joint"]["target"], dict(version="v2", conditions="prod"))
        self.assertEqual([obs["source"] for obs in joint["basis"][0]["evidence"]], ["backup"])
        ctx = self.store.context(task_id=task, strict=True, for_use=True)
        rows = ctx["matches"][0]["claims"]
        self.assertEqual([row["action"] for row in rows], ["use", "use"])
        self.assertNotIn("hidden reading sensor.a", canonical([ctx, joint]))
        self.assertEqual(self.store.finish_task(task, "Complete", conclusions=["a", "b"],
                                               expected_revision=3, strict=True)["status"], "done")

    def test_complete_watch_basis_is_portable_but_cannot_guess_a_common_target(self):
        path = self.root / "schema"
        path.write_bytes(b"integer")
        self.store.watch = Watch.preview(self.root, dict(workspace="lab", sources=[
            dict(kind="file", path=path.name, source="schema", conditions="prod")]))
        reading = proof("a", source="schema")
        del reading["version"]
        reading["sha256"] = sha256(path.read_bytes()).hexdigest()
        task = self.prepare(claim("a", complete_basis=True), reading, claim("b"), proof("b", "v2"))
        single = self.store.select(task, ["a"], joint=True)
        self.assertEqual(single["joint"]["target"], dict(conditions="prod", version=None))
        self.assertTrue(self.store.select(task, ["a"], joint=True, version="v3")["joint"]["usable"])
        pair = self.store.select(task, ["a", "b"], joint=True)
        self.assertEqual(pair["joint"]["reason"], "no_common_target")
        self.assertNotIn("hidden", canonical(pair))
        before = self.store.audit()
        with self.assertRaisesRegex(ConflictError, "no common conditions"):
            self.store.finish_task(task, "Complete", conclusions=["a", "b"], strict=True, expected_revision=3)
        self.assertEqual(before, self.store.audit())
        self.assertTrue(self.store.select(task, ["a", "b"], version="v2", joint=True)["joint"]["usable"])
        self.store.finish_task(task, "Complete", conclusions=["a", "b"], version="v2",
                               strict=True, expected_revision=3)
        path.write_bytes(b"string")
        self.assertFalse(self.store.select(task, ["a"], joint=True, version="v2")["joint"]["usable"])

    def test_rechecking_a_stale_meter_cannot_resolve_an_unknown_project(self):
        task = self.prepare(claim("a"), proof("a"))
        self.store.verify_source(task, "sample.sensor.a", version="meter-8", conditions="prod",
                                 expected_revision=3, reason="changed")
        for version in (None, "v2"):
            with self.subTest(version=version):
                plan = self.store.recheck_plan(strict=True, version=version, max_checks=1)
                self.assertEqual((plan["bundle"]["would_clear"], plan["bundle"]["manual"]), (0, 1))
                affected, = plan["checks"][0]["affected"]
                self.assertIn("version_unknown", [row["reason"] for row in affected["remaining"]])

    def test_unknown_experiment_version_does_not_refute_a_hypothesis(self):
        attempt = dict(kind="attempt", id="run", hypotheses=["a"], status="refuted", text="Check",
                       seconds=3, cost=0, version=UNKNOWN, conditions="prod", source="sensor.a",
                       evidence_id="sample.sensor.a", result="Sample", retry_when="changed")
        for project in (UNKNOWN, None):
            with self.subTest(project=project):
                task = self.prepare(claim("a"), dict(proof("a", project), stance="contradicts"), attempt)
                result = self.store.recommend(task, version=UNKNOWN, conditions="prod")
                self.assertEqual(result["excluded_hypotheses"], [])
                self.assertEqual(result["attempts"][0]["source_issue"], "version_unknown")
        del attempt["evidence_id"]
        task = self.prepare(claim("a"), attempt)
        result = self.store.recommend(task, strict=True, version=UNKNOWN, conditions="prod")
        self.assertEqual(result["excluded_hypotheses"], [])
        self.assertIn("version_unknown", result["attempts"][0]["reasons"])

    def test_cli_json_human_context_and_finish(self):
        task = self.prepare(claim("a"), proof("a"))
        before = self.store.audit()

        def run(*args, expected=0):
            output, error = StringIO(), StringIO()
            with redirect_stdout(output), redirect_stderr(error):
                code = cli.main(["--db", str(self.store.path), "--actor", "tester", "--strict", *args])
            self.assertEqual(code, expected, error.getvalue())
            text = error.getvalue() if expected else output.getvalue()
            self.assertIn("version_unknown", text)
            self.assertNotIn("hidden", text)
            return text

        selected = json.loads(run("--json", "select", task, "a", "--joint"))
        self.assertEqual(selected, self.store.select(task, ["a"], joint=True))
        run("context", "--task", task, "--for-use")
        run("--json", "finish", task, "--rev", "3", "--result", "Checked", "--conclusion", "a", expected=3)
        self.assertEqual(before, self.store.audit())

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_mcp_stdio_select_context_and_finish(self):
        from mcp import Client, StdioServerParameters

        task = self.prepare(claim("a"), proof("a"))
        before = self.store.audit()
        args = ["-B", "-m", "continuum_next", "--db", str(self.store.path), "--actor", "tester", "serve"]

        async def read():
            async with Client(StdioServerParameters(command=sys.executable, args=args)) as client:
                selected = await client.call_tool("continuum_select", dict(task_id=task, claim_ids=["a"], joint=True))
                context = await client.call_tool("continuum_context", dict(task_id=task, strict=True, for_use=True))
                failed = await client.call_tool("continuum_finish_task", dict(
                    task_id=task, expected_revision=3, result="Checked", conclusions=["a"], strict=True))
                return selected, context, failed

        selected, context, failed = asyncio.run(read())
        for result in (selected, context):
            self.assertFalse(result.is_error, str(result.content)[:500])
            self.assertIn("version_unknown", canonical(result.structured_content))
            self.assertNotIn("hidden", canonical(result.structured_content))
        self.assertTrue(failed.is_error)
        self.assertIn("version_unknown", str(failed.content))
        self.assertEqual(before, self.store.audit())
