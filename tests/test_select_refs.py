"""Ссылки на основания совместного решения, включая реальный MCP stdio."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import continuum_next
from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical


def measured(key, *parents, env="prod", quote="sample", statement="decision"):
    return [
        dict(kind="claim", id=key, text=f"{statement} {key}", requires=list(parents)),
        dict(kind="evidence", id=f"obs.{key}", claim=key, source=f"meter.{key}", version="r1",
             conditions=env, stance="supports", text=f"{quote} {key}"),
    ]


class SelectRefs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.store = Store(self.root / "events.db", actor="tester")
        self.args = ["-B", "-P", "-m", "continuum_next", "--db", str(self.store.path), "--actor", "tester"]
        self.env = dict(PYTHONPATH=str(Path(continuum_next.__file__).resolve().parents[1]), PYTHONUTF8="1")

    def record(self, entries, version="v2"):
        task = self.store.create_task("Release", "Check", "Prepare", version=version)["id"]
        self.store.claim_task(task, expected_revision=1)
        for revision, start in enumerate(range(0, len(entries), 6), 2):
            self.store.checkpoint_task(task, "Check", "Measured", expected_revision=revision, release=False,
                                       entries=entries[start:start + 6])
        return task

    def test_only_active_quotes_are_replaced_on_the_shared_basis(self):
        alternate = dict(measured("a")[1], id="other", source="other", conditions="dev")
        task = self.record([*measured("a"), alternate, *measured("b", "a"), *measured("c", "a")])
        ids = ["c", "b"]
        expected = self.store.select(task, ids, joint=True)
        self.assertEqual(self.store.select(task, ids, joint=True, evidence_mode="full"), expected)
        expected["evidence_mode"] = "refs"
        for row in expected["included"] + expected["basis"]:
            obs, = row["evidence"]
            self.assertEqual(obs.pop("text"), "sample " + row["id"])
            obs["text_omitted"] = True
        refs = self.store.select(task, ids, joint=True, evidence_mode="refs")
        self.assertEqual(refs, expected)
        self.assertEqual([row["id"] for row in refs["basis"]], ["a"])
        self.assertNotIn("other", canonical(refs))

    def test_refs_require_a_live_joint_selection(self):
        task = self.record(measured("a"))
        for mode in ("short", True, None, []):
            with self.assertRaisesRegex(ValueError, "evidence_mode"):
                self.store.select(task, ["a"], joint=True, evidence_mode=mode)
        with self.assertRaisesRegex(ValueError, "joint"):
            self.store.select(task, ["a"], evidence_mode="refs")
        with self.assertRaisesRegex(ValueError, "live"):
            self.store.select(task, ["a"], joint=True, revision=3, evidence_mode="refs")

    def test_unknown_project_version_cannot_authorize_refs(self):
        entries = measured("a")
        entries[1]["project_version"] = "git:unresolved"
        task = self.record(entries, version=None)
        refs = self.store.select(task, ["a"], joint=True, evidence_mode="refs")
        self.assertFalse(refs["joint"]["usable"])
        self.assertEqual(refs["excluded"][0]["reason"], "version_unknown")
        self.assertNotIn('"text"', canonical(refs))

    def test_cli_json_and_readable_pinned_quotes(self):
        task = self.record([*measured("a"), *measured("b", "a"), *measured("c", env="dev")])

        def cli(*args):
            return subprocess.check_output([sys.executable, *self.args, *args], cwd=self.root, encoding="utf-8",
                                           env={**os.environ, **self.env}, timeout=30)

        flags = ["--joint", "--evidence-mode", "refs"]
        refs = json.loads(cli("--json", "select", task, "b", *flags))
        self.assertEqual(refs, self.store.select(task, ["b"], joint=True, evidence_mode="refs"))
        text = cli("select", task, "b", *flags)
        for part in ("v2", "prod", "obs.a", "obs.b", f"show {task} --at 3"):
            self.assertIn(part, text)
        self.assertNotIn("sample", text)
        self.assertIn("sample a", cli("show", task, "--at", "3"))
        blocked = cli("select", task, "b", "c", *flags)
        self.assertIn("no_common_target", blocked)
        self.assertNotIn("decision", blocked)
        self.assertNotIn("show ", blocked)

    def connect(self):
        from mcp import Client, StdioServerParameters

        server = StdioServerParameters(command=sys.executable, args=[*self.args, "serve"], cwd=self.root, env=self.env)
        return Client(server, read_timeout_seconds=45)

    async def call(self, client, tool, *, error=False, **params):
        response = await client.call_tool("continuum_" + tool, params)
        self.assertEqual(bool(response.is_error), error, str(response.content)[:300])
        if error:
            return " ".join(item.text for item in response.content)
        self.assertLessEqual(len(canonical(response.structured_content).encode("utf-8")), 24576)
        return response.structured_content

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    async def test_stdio_unicode_chain_and_pinned_handoff(self):
        entries = []
        for index in range(12):
            parents = [f"n{index - 1}"] if index else []
            entries.extend(measured(f"n{index}", *parents, quote="Снимок 🌍 " * 120))
        task = self.record(entries)
        before = self.store.audit()
        full = self.store.select(task, ["n11"], joint=True)
        self.assertLess(len(canonical(full)), 24576)
        self.assertGreater(len(canonical(full).encode("utf-8")), 24576)
        async with self.connect() as client:
            short = await self.call(client, "select", task_id=task, claim_ids=["n0"], joint=True)
            self.assertEqual(short, self.store.select(task, ["n0"], joint=True))
            args = dict(task_id=task, claim_ids=["n11"], joint=True)
            error = await self.call(client, "select", error=True, **args)
            self.assertIn('evidence_mode="refs"', error)
            refs = await self.call(client, "select", evidence_mode="refs", **args)
            self.assertEqual(refs, self.store.select(task, ["n11"], joint=True, evidence_mode="refs"))
            self.assertEqual(refs["joint"]["target"], dict(version="v2", conditions="prod"))
            rows = refs["basis"] + refs["included"]
            self.assertEqual([row["id"] for row in rows], [f"n{i}" for i in range(12)])
            for row in rows:
                obs, = row["evidence"]
                self.assertEqual(obs["id"], "obs." + row["id"])
                self.assertTrue(obs["text_omitted"])
                self.assertNotIn("text", obs)
            quotes = {}
            offset = 0
            while offset is not None:
                page = await self.call(client, "handoff", task_id=task, revision=refs["revision"], offset=offset)
                self.assertEqual(page["task"]["head"], refs["head"])
                quotes.update({obs["id"]: obs["text"] for obs in page["evidence"]})
                self.assertTrue(page["next_offset"] is None or page["next_offset"] > offset)
                offset = page["next_offset"]
            self.assertEqual(quotes, {obs["id"]: obs["text"] for obs in entries if obs["kind"] == "evidence"})
        self.assertEqual(self.store.audit(), before)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    async def test_stdio_refusals_do_not_disclose_claims_or_quotes(self):
        common = [*measured("a"), *measured("b", "a")]
        counter = dict(measured("a")[1], id="counter", source="independent", stance="contradicts")
        withdrawal = dict(kind="withdraw", target="obs.a", reason="obsolete")
        cases = [
            (self.record([*common, *measured("c", env="dev")]), ["b", "c"], "no_common_target"),
            (self.record([*common, counter]), ["b"], "contested"),
            (self.record([*common, withdrawal]), ["b"], "proposed"),
        ]
        async with self.connect() as client:
            for task, ids, cause in cases:
                refs = await self.call(client, "select", task_id=task, claim_ids=ids, joint=True, evidence_mode="refs")
                self.assertEqual(refs, dict(self.store.select(task, ids, joint=True), evidence_mode="refs"))
                self.assertFalse(refs["joint"]["usable"])
                self.assertEqual(refs["joint"]["blocking_ids"], ids)
                self.assertEqual(refs["included"] + refs["basis"], [])
                self.assertIn(cause, canonical(refs["excluded"]))
                for field in ("text", "evidence", "text_omitted", "withdrawal", "test", "scope"):
                    self.assertNotIn(f'"{field}"', canonical(refs))
            for mode in ("unknown", False):
                await self.call(client, "select", task_id=task, claim_ids=ids, joint=True, evidence_mode=mode,
                                error=True)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    async def test_stdio_watch_changed_between_read_and_followup(self):
        task = self.record([*measured("a"), *measured("b", "a")])
        requirements = self.root / "requirements.txt"
        requirements.write_bytes(b"client==r1\n")
        config = self.root / "watch.json"
        source = dict(kind="dependency", package="client", path=requirements.name, source="meter.a", conditions="prod")
        config.write_text(json.dumps(dict(workspace="lab", sources=[source])), encoding="utf-8")
        self.args.extend(["--watch", str(config)])
        watched = Store(self.store.path, actor="tester", watch=config)
        before = watched.audit()
        async with self.connect() as client:
            args = dict(task_id=task, claim_ids=["b"], joint=True, evidence_mode="refs")
            refs = await self.call(client, "select", **args)
            self.assertTrue(refs["joint"]["usable"])
            self.assertEqual(refs, watched.select(task, ["b"], joint=True, evidence_mode="refs"))
            pin = dict(revision=refs["revision"], watch_digest=refs["watch"]["digest"])
            quote = await self.call(client, "handoff", task_id=task, **pin)
            self.assertEqual(quote["evidence"][0]["text"], "sample a")
            requirements.write_bytes(b"client==r2\n")
            with self.assertRaises(ConflictError):
                watched.select(task, ["b"], joint=True, evidence_mode="refs", **pin)
            await self.call(client, "select", **args, **pin, error=True)
            await self.call(client, "handoff", task_id=task, **pin, error=True)
            changed = await self.call(client, "select", **args)
            self.assertFalse(changed["joint"]["usable"])
            self.assertNotIn("decision", canonical(changed))
        self.assertEqual(watched.audit(), before)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    async def test_stdio_even_refs_too_large_reports_bytes_and_continuation(self):
        entries = []
        for index in range(6):
            parents = [f"n{index - 1}"] if index else []
            entries.extend(measured(f"n{index}", *parents, statement="🔬" * 1100))
        task = self.record(entries)
        async with self.connect() as client:
            error = await self.call(client, "select", task_id=task, claim_ids=["n5"], joint=True, evidence_mode="refs",
                                    error=True)
            refs = self.store.select(task, ["n5"], joint=True, evidence_mode="refs")
            required = len(canonical(refs).encode("utf-8"))
            self.assertGreater(required, 24576)
            for part in (str(required), "24576", "refs", "continuum_handoff", f"revision={refs['revision']}", "CLI"):
                self.assertIn(part, error)
