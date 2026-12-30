"""Ссылки на наблюдения при ограниченном бюджете контекста."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from continuum_next.compact import expand_context
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


def observation(key, number, length, conditions="unit"):
    return dict(kind="evidence", id=f"obs{key}-{number}", claim=key, source=f"fixture/{key}/{number}",
                version="r1", conditions=conditions, stance="supports", text=f"Measurement {number}".ljust(length, "."))


class EvidenceRefs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.cwd = root / "export"
        self.cwd.mkdir()
        project = resolve_project(self.cwd, root / "profile")
        self.store = ProjectStore(project, actor="tester")
        self.ws = project.workspace
        self.args = ["-B", "-P", "-m", "continuum_next", "--auto", "--home", str(project.home), "--strict"]
        self.env = dict(PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTHONUTF8="1")
        self.target = dict(version="v1", conditions="unit", strict=True)

    def record(self, entries):
        task = self.store.create_task("Export", "Measure", "Review", self.ws, version="v1")["id"]
        self.store.claim_task(task, self.ws, expected_revision=1)
        for revision, start in enumerate(range(0, len(entries), 10), 2):
            self.store.checkpoint_task(task, "Review", "OK", self.ws, expected_revision=revision,
                                       release=False, entries=entries[start:start + 10])
        return task

    def test_budget_and_full_fidelity_after_expansion(self):
        entries = []
        for i in range(20):
            key = f"fact{i}"
            entries.append(dict(kind="claim", id=key, text=f"Категория {i}", requires=["fact0"] if i else []))
            entries.extend(observation(key, j, 900) for j in range(2))
        task = self.record(entries)
        opts = dict(self.target, workspace=self.ws, task_id=task, for_use=True)
        full = self.store.context(**opts, max_bytes=65536)
        self.assertEqual(full, self.store.context(**opts, max_bytes=65536, evidence_mode="full"))
        self.assertGreater(self.store.context(**opts, max_bytes=12288)["matches"][0]["omitted_claims"], 0)
        full["evidence_mode"] = "refs"
        for claim in full["matches"][0]["claims"]:
            self.assertEqual(claim["action"], "use")
            for item in claim["evidence"]:
                del item["text"]
                item["text_omitted"] = True
        for fit in (False, True):
            reply = self.store.context(**opts, max_bytes=12288, evidence_mode="refs", fit_compact=fit)
            self.assertLessEqual(len(canonical(reply).encode()), 12288)
            self.assertEqual(expand_context(reply), full)

    def test_search_uses_quotes_and_preserves_warning_reasons(self):
        task = self.record([dict(kind="claim", id="a", text="Current"), observation("a", 1, 50),
                            observation("a", 2, 50, "prod"), dict(kind="claim", id="b", text="Old"),
                            observation("b", 3, 50, "prod"), dict(kind="withdraw", target="b", reason="Old")])
        opts = dict(self.target, workspace=self.ws, for_use=True, query="Measurement", require_match=True)
        full = self.store.context(**opts)
        refs = self.store.context(**opts, evidence_mode="refs")
        self.assertEqual(refs, self.store.context(**opts, evidence_mode="refs", full_scan=True))
        self.assertEqual(refs["matches"][0]["task_id"], task)
        active, withdrawn = refs["matches"][0]["claims"]
        self.assertEqual(withdrawn["action"], "exclude")
        self.assertEqual(withdrawn, full["matches"][0]["claims"][1])
        self.assertEqual(active["evidence"][1], full["matches"][0]["claims"][0]["evidence"][1])
        self.assertNotIn("Measurement", canonical(refs))
        self.assertNotIn("Old", canonical(refs))

    def test_rule_omits_duplicate_primary_quote(self):
        rule = self.store.publish_rule("meter", "Check", self.ws, expected_revision=0, kind="constraint",
                                       scope="app", source="meter", reason="Primary measurement",
                                       version="r1", conditions="unit", project_version="v1")
        reply = self.store.context(task_id=rule["id"], workspace=self.ws, for_use=True,
                                   evidence_mode="refs", **self.target)
        card, = reply["matches"]
        self.assertTrue(card["rule"]["reason_omitted"])
        self.assertEqual(card["rule"]["scope"], "app")
        self.assertNotIn("Primary measurement", canonical(reply))

    def test_argument_validation_and_page_binding(self):
        for mode in (None, 1, False, [], "short"):
            with self.assertRaisesRegex(ValueError, "evidence_mode"):
                self.store.recall("Export", evidence_mode=mode)
            with self.assertRaisesRegex(ValueError, "evidence_mode"):
                self.store.context("Export", self.ws, for_use=True, evidence_mode=mode)
        with self.assertRaisesRegex(ValueError, "for_use"):
            self.store.context("Export", self.ws, evidence_mode="refs")
        for i in range(2):
            self.store.remember(f"Export {i}", "OK", observation="Checked", source="test", version="r1",
                                conditions="unit", project_version="v1")
        for mode, other in (("refs", "full"), ("full", "refs")):
            opts = dict(self.target, query="Export", limit=1, evidence_mode=mode)
            first = self.store.recall(**opts, page="first")["current"]
            token = first["next_page"]
            self.assertTrue(token)
            with self.assertRaisesRegex(ValueError, "restart"):
                self.store.recall(**dict(opts, evidence_mode=other), page=token)
            last = self.store.recall(**opts, page=token)["current"]
            self.assertIsNone(last["next_page"])
            self.assertNotEqual(first["matches"][0]["task_id"], last["matches"][0]["task_id"])

    def test_cli_shows_pinned_history_and_recall_matches_python(self):
        task = self.record([dict(kind="claim", id="count", text="Count"), observation("count", 1, 80)])

        def cli(*args):
            return subprocess.check_output([sys.executable, *self.args, *args], cwd=self.cwd,
                                           env={**os.environ, **self.env}, encoding="utf-8", timeout=30)

        flags = ["--version", "v1", "--conditions", "unit", "--evidence-mode", "refs"]
        text = cli("context", "--task", task, "--for-use", *flags)
        self.assertIn("без цитат", text)
        self.assertIn(f"show {task} --at 3", text)
        self.assertNotIn("Measurement", text)
        self.assertIn("Measurement", cli("show", task, "--at", "3"))
        self.assertEqual(json.loads(cli("--json", "recall", "Export", *flags)),
                         self.store.recall("Export", evidence_mode="refs", **self.target))

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    async def test_mcp_keeps_all_24_sources_and_pinned_quotes_are_readable(self):
        from mcp import Client, StdioServerParameters

        observations = [observation("count", j, 1024) for j in range(24)]
        task = self.record([dict(kind="claim", id="count", text="Count"), *observations])
        server = StdioServerParameters(command=sys.executable, args=[*self.args, "serve"], cwd=self.cwd, env=self.env)
        async with Client(server, mode="legacy", read_timeout_seconds=45) as client:
            async def call(tool, **params):
                result = await client.call_tool("continuum_" + tool, params)
                self.assertFalse(result.is_error, str(result.content)[:300])
                self.assertLessEqual(len(canonical(result.structured_content).encode()), 24576)
                return result.structured_content

            opts = dict(self.target, query="Export", semantic=True, for_use=True, fit_compact=True)
            full = expand_context(await call("context", **opts))
            self.assertEqual(full["matches"][0]["omitted_claims"], 1)
            refs = expand_context(await call("context", **opts, evidence_mode="refs"))
            card, = refs["matches"]
            self.assertEqual(card["task_id"], task)
            claim, = card["claims"]
            self.assertEqual(claim["action"], "use")
            self.assertEqual([o["id"] for o in claim["evidence"]], [o["id"] for o in observations])
            self.assertTrue(all(o["text_omitted"] and "text" not in o for o in claim["evidence"]))
            recall = await call("recall", query="Export", evidence_mode="refs", **self.target)
            self.assertEqual(recall["current"]["matches"], [card])
            quotes = {}
            offset = 0
            while offset is not None:
                page = await call("handoff", task_id=task, revision=card["revision"], offset=offset)
                quotes.update({item["id"]: item["text"] for item in page["evidence"]})
                offset = page["next_offset"]
            self.assertEqual(quotes, {item["id"]: item["text"] for item in observations})
            for mode in ("refs", True, "unknown"):
                error = await client.call_tool("continuum_context", dict(task_id=task, evidence_mode=mode))
                self.assertTrue(error.is_error)
