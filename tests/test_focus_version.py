"""Одна целевая версия для сводки, контекста и приёмки."""
import asyncio
from contextlib import chdir, redirect_stdout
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


class FocusVersion(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = Store(self.root / "memory.sqlite", actor="review", strict=True)

    def task(self, version="v1", *, store=None, measured="v2", identified=True):
        store = store or self.store
        ws = store.scope or "lab"
        key = store.create_task("Latency", "SLA", "test", ws, version=version)["id"]
        store.claim_task(key, ws, expected_revision=1)
        obs = dict(kind="evidence", id="b", source="meter", claim="B", stance="supports",
                   text="measured", conditions="prod", project_version=measured)
        if identified:
            obs["version"] = "source-1"
        entries = [dict(kind="claim", id="B", text="latency within SLA"), obs]
        store.checkpoint_task(key, "verify", "result", ws, entries=entries, release=False, expected_revision=2)
        return key

    def compare(self, store, key, target, action, *, conditions="prod", **filters):
        query = dict(task_id=key, workspace=store.scope or "lab", conditions=conditions, **filters)
        context = store.context(**query, for_use=True)
        self.assertEqual(context, store.context(**query, for_use=True, full_scan=True))
        brief = store.brief(**query)
        self.assertEqual((context["version"], brief["version"]), (target, target))
        claim, = context["matches"][0]["claims"]
        row, = brief["warnings"] + brief["decisions"]
        self.assertEqual((claim["id"], claim["action"]), ("B", action))
        self.assertEqual((row["claim"], row["action"]), ("B", action))
        if action == "recheck":
            self.assertEqual(row["reasons"], claim["reasons"])
            self.assertNotIn("latency within SLA", canonical([brief, context]))
            self.assertNotIn("next_step", brief["proposed"])
        return brief

    def test_brief_and_context_share_default_version(self):
        key = self.task()
        before = self.store.audit()
        with self.assertRaisesRegex(ConflictError, "version_different"):
            self.store.finish_task(key, "done", expected_revision=3, conditions="prod", conclusions=["B"],
                                   entries=[dict(kind="claim", id="C", text="must roll back")])
        self.assertEqual(self.store.audit(), before)
        default = self.compare(self.store, key, "v1", "recheck")
        self.assertIn("version_different", default["warnings"][0]["reasons"])
        small = self.store.brief(key, conditions="prod", max_bytes=1024)
        self.assertLessEqual(len(canonical(small).encode()), 1024)
        self.assertEqual(small["warnings"][0]["action"], "recheck")
        self.assertNotIn("latency within SLA", canonical(small))
        self.assertEqual(default, self.compare(self.store, key, "v1", "recheck", version="v1"))
        self.compare(self.store, key, "v2", "use", version="v2")
        self.compare(self.store, key, "v2", "recheck", version="v2", conditions="stage")
        self.compare(self.store, key, "source-1", "recheck", version="source-1")
        self.assertEqual(self.store.audit(), before)

    def test_strict_store_or_request(self):
        key = self.task("v2", identified=False)
        reader = Store(self.store.path)
        self.compare(reader, key, "v2", "use")
        strict = self.compare(reader, key, "v2", "recheck", strict=True)
        self.assertIn("source_identity_unknown", strict["warnings"][0]["reasons"])
        self.assertEqual(strict, self.compare(self.store, key, "v2", "recheck", strict=False))

    def test_head_precedes_recorded_version_and_unresolved_is_not_a_fallback(self):
        git = self.root / ".git"
        git.mkdir()
        revision = "a" * 40
        (git / "HEAD").write_text(revision, encoding="ascii")
        home = self.root / "home"
        project = resolve_project(self.root, home)
        profile = home / "bindings" / (project.identity + ".json")
        profile.parent.mkdir(parents=True)
        profile.write_text('{"schema":1,"strict":true}', encoding="utf-8")
        store = ProjectStore(resolve_project(self.root, home))
        key = self.task(store=store, measured=revision)
        self.assertTrue(self.compare(store, key, revision, "use", strict=False)["strict"])
        self.compare(store, key, "v1", "recheck", version="v1")
        (git / "HEAD").write_text("ref: refs/heads/missing", encoding="ascii")
        unknown = self.compare(store, key, "git:unresolved", "recheck")
        self.assertIn("version_unknown", unknown["warnings"][0]["reasons"])
        self.compare(store, key, revision, "use", version=revision)

    def test_cli_select_with_unresolved_git_does_not_fall_back_to_task_version(self):
        git = self.root / ".git"
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/missing", encoding="ascii")
        home = self.root / "home"
        store = ProjectStore(resolve_project(self.root, home))
        key = self.task(store=store, measured="v1")

        def select(*args):
            output = StringIO()
            with chdir(self.root), redirect_stdout(output):
                code = cli.main(["--auto", "--home", str(home), "--strict", "--json",
                                 "select", key, "B", "--conditions", "prod", *args])
            self.assertEqual(code, 0)
            return json.loads(output.getvalue())

        live = select()
        self.assertEqual(live["included"], [])
        self.assertEqual(live["excluded"][0]["reason"], "version_unknown")
        self.assertTrue(select("--version", "v1")["included"])
        self.assertTrue(select("--at", "3")["included"])

    def test_plan_groups_by_each_tasks_target_unless_a_common_target_is_given(self):
        self.compare(self.store, self.task(None), None, "use")
        first, second, third = self.task(), self.task(), self.task("v3")
        self.task("v2")
        plan = self.store.recheck_plan(conditions="prod")
        self.assertIsNone(plan["version"])
        self.assertEqual(len(plan["checks"]), 2)
        self.assertEqual({c["project_version"]: {r["task_id"] for r in c["affected"]} for c in plan["checks"]},
                         {"v1": {first, second}, "v3": {third}})
        common, = self.store.recheck_plan(version="v4", conditions="prod")["checks"]
        self.assertEqual((common["project_version"], common["affected_count"]), ("v4", 5))
        self.assertEqual(self.store.recheck_plan(version="v2", conditions="prod")["checks"], [])

    def test_cli(self):
        key = self.task()
        for args, expected in ((["brief", key], self.store.brief(key, conditions="prod")),
                               (["context", "--task", key, "--for-use"],
                                self.store.context(task_id=key, conditions="prod", for_use=True))):
            output = StringIO()
            with redirect_stdout(output):
                code = cli.main(["--db", str(self.store.path), "--strict", "--json", *args, "--conditions", "prod"])
            self.assertEqual(code, 0)
            result = json.loads(output.getvalue())
            self.assertEqual(result["version"], "v1")
            self.assertEqual(result, expected)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_mcp(self):
        from mcp import Client, StdioServerParameters

        key = self.task()
        args = ["-B", "-m", "continuum_next", "--db", str(self.store.path), "serve"]

        async def read():
            async with Client(StdioServerParameters(command=sys.executable, args=args)) as client:
                query = dict(task_id=key, conditions="prod", strict=True)
                for tool, filters in (("brief", query), ("context", dict(query, for_use=True))):
                    result = await client.call_tool("continuum_" + tool, filters, read_timeout_seconds=20)
                    self.assertFalse(result.is_error, str(result.content)[:600])
                    self.assertEqual(result.structured_content["version"], "v1")
                    self.assertEqual(result.structured_content, getattr(self.store, tool)(**filters))

        asyncio.run(read())
