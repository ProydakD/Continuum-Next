"""Связанные чтения сохраняют адреса, цели, происхождение и бюджет ответа."""
import asyncio
from contextlib import chdir, redirect_stdout
from copy import deepcopy
import importlib.util
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest

import continuum_next
from continuum_next import ConflictError, Store, cli
from continuum_next.compact_sources import SHARED, compact_context, expand_context
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


TARGET = dict(version="r7", conditions="office")
SOURCE = "проверка/" + "составной-адрес/" * 9 + "calibration.csv"


class LinkedReads(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.project = root / "app"
        self.project.mkdir()
        (self.project / "package.json").write_bytes(b"{}")
        self.profile = root / "profile"
        self.store = ProjectStore(resolve_project(self.project, self.profile), actor="operator", strict=True)
        self.ws = self.store.scope

    def sources(self):
        for title in ("north", "south"):
            task = self.store.create_task("Thermostat " + title, "Calibrate", "Inspect", self.ws, version="r7")
            self.store.claim_task(task["id"], self.ws, expected_revision=1)
            entries = []
            for n in range(6):
                entries.extend([
                    dict(kind="claim", id=f"c{n}", text=f"Temperature {title} {n}"),
                    dict(kind="evidence", claim=f"c{n}", id=f"e{n}", source=SOURCE,
                         stance="supports", text=f"Measured {title} {n}", conditions="office",
                         version=f"{title}-{n}")])
            self.store.checkpoint_task(task["id"], "Later", "Ready", self.ws, expected_revision=2, entries=entries)

    def publication(self, count=6):
        origin = {}
        for n in range(count):
            rule = self.store.publish_rule(f"t{n}", "Temperature", self.ws, expected_revision=0,
                                           kind="constraint", scope="ozone", reason="Calibration",
                                           source="calibration.csv", conditions="office", version="meter",
                                           project_version="r7", **origin)
            origin = dict(origin_task=rule["id"], origin_evidence="primary")
        return rule["key"]

    def invoke(self, *args):
        buf = StringIO()
        with chdir(self.project), redirect_stdout(buf):
            status = cli.main(["--auto", "--home", str(self.profile), "--strict", *args])
        self.assertEqual(status, 0)
        return buf.getvalue()

    def test_dictionary_shares_only_the_label_preserving_local_ids_and_quotes(self):
        self.sources()
        for mode in ("full", "refs"):
            with self.subTest(mode=mode):
                opts = dict(TARGET, for_use=True, evidence_mode=mode)
                native = self.store.context("Thermostat", self.ws, **opts)
                before = canonical(native)
                shared = self.store.context("Thermostat", self.ws, share_sources=True, **opts)
                self.assertEqual(shared["schema"], SHARED)
                self.assertEqual(shared["sources"], [SOURCE])
                transmitted = canonical(shared)
                self.assertEqual(expand_context(shared), native)
                self.assertEqual(canonical(shared), transmitted)
                self.assertLess(len(canonical(shared).encode()), len(canonical(compact_context(native)).encode()))
                self.assertEqual(expand_context(json.loads(transmitted)), native)
                self.assertEqual(compact_context(native, share_sources=True), shared)
                self.assertEqual(canonical(native), before)
                self.assertEqual(len(native["matches"]), 2)
                for card in native["matches"]:
                    self.assertEqual(len(card["claims"]), 6)
                    for claim in card["claims"]:
                        obs, = claim["evidence"]
                        self.assertEqual(claim["action"], "use")
                        self.assertEqual(obs["source"], SOURCE)
                        self.assertEqual(obs.get("text_omitted", False), mode == "refs")
                        self.assertEqual("text" in obs, mode == "full")
        for value in (True, -1, 1):
            bad = deepcopy(shared)
            evidence = bad["matches"][0]["evidence"]
            evidence["rows"][0][evidence["columns"].index("source")] = value
            with self.assertRaisesRegex(ValueError, "source"):
                expand_context(bad)

    def test_compaction_fits_its_page_without_reusing_foreign_references(self):
        self.sources()
        for budget in (2048, 4096, 8192, 12288, 24576):
            opts = dict(TARGET, for_use=True, max_bytes=budget, fit_compact=True,
                        share_sources=True, evidence_mode="refs", limit=1)
            first = self.store.context("Thermostat", self.ws, page="first", **opts)
            second = self.store.context("Thermostat", self.ws, page=first["next_page"], **opts)
            self.assertIsNone(second["next_page"])
            ids = set()
            for page in (first, second):
                self.assertLessEqual(len(canonical(page).encode()), budget)
                card, = expand_context(page)["matches"]
                ids.add(card["task_id"])
                self.assertNotIn("Measured", canonical(page))
            self.assertEqual(len(ids), 2)
            with self.assertRaisesRegex(ValueError, "restart"):
                self.store.context("Thermostat", self.ws, page=first["next_page"], **(opts | {"share_sources": False}))

    def test_trace_requires_the_live_reader_and_all_linked_revisions(self):
        key = self.publication()
        full = self.store.rule_trace(key, self.ws, **TARGET)
        before = self.store.audit(self.ws)
        for budget in (1024, 4096, 8192, 12288, 24576):
            opts = dict(TARGET, max_bytes=budget, revision=1)
            steps = []
            page = self.store.rule_trace(key, self.ws, **TARGET, max_bytes=budget)
            while True:
                self.assertLessEqual(len(canonical(page).encode()), budget)
                self.assertTrue(page["steps"])
                self.assertTrue(page["usable_with_origin"])
                steps.extend(page["steps"])
                if page["next_offset"] is None:
                    break
                self.assertEqual(page["next_offset"], len(steps))
                page = self.store.rule_trace(key, self.ws, offset=len(steps), digest=page["digest"], **opts)
            self.assertEqual(full["steps"], steps)
        self.assertEqual(self.store.audit(self.ws), before)
        pin = dict(TARGET, revision=1, offset=1, digest=page["digest"])
        with self.assertRaises(ConflictError):
            self.store.rule_trace(key, self.ws, **(pin | {"revision": 2}))
        with self.assertRaises(ConflictError):
            self.store.rule_trace(key, self.ws, **(pin | {"conditions": "field"}))
        with self.assertRaisesRegex(ConflictError, "restart"):
            self.store.rule_trace(key, self.ws, **pin, max_bytes=4096)
        self.store.retire_rule("t0", "archive", self.ws, expected_revision=1)
        with self.assertRaisesRegex(ConflictError, "restart"):
            self.store.rule_trace(key, self.ws, **pin)
        after = self.store.rule_trace(key, self.ws, **TARGET)
        self.assertFalse(after["usable_with_origin"])
        self.assertIn("retired", cli.render(after))

    def test_retrieve_pins_rule_pages_and_rejects_a_changed_origin(self):
        key = self.publication(9)
        full = self.store.rule_trace(key, self.ws, **TARGET)
        args = dict(key=key, max_bytes=2048, **TARGET)
        first = self.store.retrieve(self.ws, **args)
        self.assertTrue(first["next_page"])
        page = first
        steps = []
        seen = set()
        while True:
            self.assertEqual((page["route"], page["fallback"]), ("rule_trace", "trace_pages"))
            self.assertEqual(self.store.rule_trace(**page["target"]), page["result"])
            self.assertEqual(page["target"]["revision"], 1)
            self.assertLessEqual(len(canonical(page).encode()), 2048)
            steps.extend(page["result"]["steps"])
            cursor = page["next_page"]
            if cursor is None:
                break
            self.assertNotIn(cursor, seen)
            seen.add(cursor)
            page = self.store.retrieve(self.ws, page=cursor, **args)
        self.assertEqual(steps, full["steps"])
        self.store.retire_rule("t0", "archive", self.ws, expected_revision=1)
        with self.assertRaisesRegex(ConflictError, "restart"):
            self.store.retrieve(self.ws, page=first["next_page"], **args)
        self.assertEqual(self.store.retrieve(self.ws, key=key, revision=1, **TARGET)["status"], "blocked")

    def test_question_becomes_ambiguous_when_another_rule_is_published(self):
        self.store = Store(self.profile / "shared.sqlite3", actor="operator", strict=True)
        key = self.publication(9)
        args = dict(key=key, query="Is the climate rule current?", max_bytes=2048, **TARGET)
        publication = dict(kind="constraint", scope="ozone", reason="Calibration", source="meter.csv",
                           conditions="office", version="meter", project_version="r7", expected_revision=0)
        self.store.publish_rule("climate", "Another workspace", "elsewhere", **publication)
        first = self.store.retrieve(self.ws, **args)
        self.assertTrue(first["next_page"])
        self.assertEqual(self.store.rule_trace(**first["target"]), first["result"])
        self.store.publish_rule("climate", "Another rule", self.ws, **publication)
        self.store.retire_rule("climate", "Revised", self.ws, expected_revision=1)
        before = self.store.audit(self.ws)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.retrieve(self.ws, page=first["next_page"], **args)
        self.assertEqual(self.store.retrieve(self.ws, **args)["reason"], "conflicting_fields")
        self.assertEqual(self.store.audit(self.ws), before)

    def test_exact_database_copy_cannot_continue_the_original_read(self):
        self.sources()
        options = dict(TARGET, workspace=self.ws, for_use=True, limit=1, share_sources=True)
        token = self.store.context("Thermostat", page="first", **options)["next_page"]
        reader = ProjectStore(self.store.project, actor="another", strict=True)
        self.assertIsNone(reader.context("Thermostat", page=token, **options)["next_page"])
        backup = self.profile / "copy.db"
        original = Store(self.store.path, strict=True)
        original.backup(backup)
        copy = Store(backup, strict=True)
        other = original.context("Thermostat", page="first", **options)["next_page"]
        for token in (token, other):
            with self.assertRaisesRegex(ValueError, "restart"):
                copy.context("Thermostat", page=token, **options)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_cli_and_stdio_match_the_python_pages(self):
        from mcp import Client, StdioServerParameters

        self.sources()
        key = self.publication()
        cases = [
            ("rule_trace", dict(key=key, revision=1, max_bytes=1024),
             ["rule-trace", key, "--rev", "1", "--max-bytes", "1024"]),
            ("retrieve", dict(key=key, revision=1, max_bytes=2048),
             ["retrieve", "--key", key, "--at", "1", "--max-bytes", "2048"]),
            ("context", dict(query="Thermostat", for_use=True, share_sources=True),
             ["context", "Thermostat", "--for-use", "--share-sources"]),
            ("recall", dict(query="Thermostat", share_sources=True, fit_compact=True, include_archive=False, explain=True),
             ["recall", "Thermostat", "--no-archive", "--share-sources", "--fit-compact", "--explain"]),
        ]
        server = StdioServerParameters(command=sys.executable, args=[
            "-B", "-m", "continuum_next", "--auto", "--home", str(self.profile), "--strict", "serve"],
            cwd=self.project, env=dict(PYTHONPATH=str(Path(continuum_next.__file__).resolve().parents[1])))

        async def run():
            async with Client(server) as client:
                for method, params, args in cases:
                    opts = dict(TARGET, **params)
                    expected = getattr(self.store, method)(**opts, **({} if method == "recall" else {"workspace": self.ws}))
                    response = await client.call_tool("continuum_" + method, opts)
                    self.assertFalse(response.is_error, str(response.content)[:500])
                    self.assertEqual(response.structured_content, expected)
                    self.assertEqual(json.loads(self.invoke("--json", *args, "--version", "r7", "--conditions", "office")),
                                     expected)

        asyncio.run(run())
