"""Отбор, происхождение и пригодность — разные решения, включая резервное чтение."""
import asyncio
import importlib.util
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from continuum_next import store
from continuum_next.compact import compact_context, expand_context
from continuum_next.embeddings import EncoderError
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


class RecallModes(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        folder = root / "проект"
        folder.mkdir()
        (folder / "package.json").write_text("{}", encoding="utf-8")
        self.project = resolve_project(folder, root / "home")
        self.store = ProjectStore(self.project, actor="reader")
        self.ws = self.project.workspace
        self.target = dict(version="v9", conditions="unit")
        self.path = "catalog/measure/readBore.ts"
        args = dict(kind="constraint", scope="engine", source=self.path, conditions="unit",
                    version="calibration-2", project_version="v9", expected_revision=0)
        source = self.store.publish_rule("meter", "Исходное значение", self.ws, reason="замер", **args)
        self.copy = self.store.publish_rule("limits", "Прежний допуск", self.ws, reason="Перенос допуска",
                                            origin_task=source["id"], origin_evidence="primary", **args)["id"]
        self.store.retire_rule("meter", "Перекалибровка", self.ws, expected_revision=1)
        for i in range(3):
            self.store.remember(f"Счётчик {i}", "Размер", observation="Оценка", source=f"metrics/count{i}.ts",
                                version="sample", project_version="v9", conditions="unit")

    def test_brief_keeps_origin_warning_before_optional_instructions(self):
        page = self.store.brief(self.copy, self.ws, **self.target, require_origin=True,
                                strict=True, max_bytes=1024)
        self.assertLessEqual(len(canonical(page).encode()), 1024)
        self.assertEqual(page["decisions"], [])
        self.assertEqual(page["omitted"]["warnings"], 0)
        warning, = page["warnings"]
        self.assertEqual((warning["action"], warning["origin_issue"]["reason"]), ("recheck", "retired"))
        self.assertIn("--require-origin", page["read_more"])
        self.assertNotIn("Прежний допуск", canonical(page))

    def test_strict_and_two_filters_are_independent_across_transports(self):
        initial = self.store.audit(self.ws, diagnostics=True)
        for strict, origin, match in product((False, True), repeat=3):
            opts = dict(self.target, strict=strict, require_origin=origin, require_match=match)
            with self.subTest(**opts):
                current = self.store.recall(self.path, include_archive=False, **opts)["current"]
                self.assertEqual(current.get("match_status"), "matched" if match else None)
                self.assertEqual(len(current["matches"]), 1 if match else 4)
                self.assertEqual(current["omitted_tasks"], 0)
                card = current["matches"][0]
                self.assertEqual(card["task_id"], self.copy)
                self.assertEqual(card["claims"][0]["action"], "recheck" if origin else "use")
                for text in ("Прежний допуск", "Перенос допуска"):
                    self.assertEqual(text in canonical(current), not origin)
                self.assertEqual(expand_context(compact_context(current)), current)
                for scan in (False, True):
                    same = self.store.context(self.path, self.ws, full_scan=scan, for_use=True, semantic=True,
                                              fit_compact=True, max_bytes=12288, **opts)
                    self.assertEqual(expand_context(same), current)
        self.assertEqual(self.store.audit(self.ws, diagnostics=True), initial)

    def test_encoder_failure_reuses_transaction_and_both_guards(self):
        reader = ProjectStore(self.project, encoder_dir=self.store.path.parent / "missing", strict=True)
        opts = dict(self.target, require_origin=True, require_match=True)
        with self.assertRaises(EncoderError):
            reader.context(self.path, self.ws, semantic=True, **opts)
        with (patch.object(reader, "_observe", wraps=reader._observe) as watch,
              patch.object(reader, "_connect", wraps=reader._connect) as connect):
            result = reader.recall(self.path, **opts)
            self.assertEqual((watch.call_count, connect.call_count), (1, 1))
        self.assertTrue(result["encoder_warning"])
        hit, = result["current"]["matches"]
        self.assertEqual(hit["rule"]["origin_issue"]["reason"], "retired")
        self.assertNotIn("Прежний допуск", canonical(result))
        absent = reader.recall("optics/lens/inspectCoating.ts", **opts)["current"]
        self.assertEqual((absent["match_status"], absent["matches"], absent["omitted_tasks"]),
                         ("insufficient", [], 0))
        self.assertTrue(absent["match_reason"])

    def test_page_rejects_mode_switches_in_both_directions(self):
        for origin, match in product((False, True), repeat=2):
            opts = dict(self.target, for_use=True, require_origin=origin, require_match=match)
            start = self.store.context("Счётчик", self.ws, page="first", max_bytes=2048, limit=1, **opts)
            token = start["next_page"]
            self.assertTrue(token)
            for name in ("require_origin", "require_match"):
                with self.assertRaisesRegex(ValueError, "restart"):
                    self.store.context("Счётчик", self.ws, page=token, **(opts | {name: not opts[name]}))
            rest = self.store.context("Счётчик", self.ws, page=token, limit=2, fit_compact=True,
                                      max_bytes=4096, **opts)
            self.assertIsNone(rest["next_page"])
            self.assertEqual(len({c["task_id"] for c in start["matches"] + rest["matches"]}), 3)
            self.assertLessEqual(len(canonical(rest).encode()), 4096)

    def test_recall_continues_the_same_search_and_only_pins_a_snapshot_when_needed(self):
        opts = dict(self.target, query="Счётчик", strict=True, require_origin=True, require_match=True)
        with patch.object(store, "_workspace_heads", wraps=store._workspace_heads) as heads:
            all_cards = self.store.recall(**opts)["current"]
            self.assertNotIn("next_page", all_cards)
            self.assertIsNone(self.store.recall(**opts, page="first")["current"]["next_page"])
            self.assertNotIn("next_page", self.store.recall(**opts, limit=1)["current"])
            heads.assert_not_called()
            first = self.store.recall(**opts, limit=1, page="first")["current"]
            self.assertEqual(heads.call_count, 1)
            token = first["next_page"]
            middle = self.store.recall(**opts, limit=1, page=token)["current"]
            self.assertEqual(heads.call_count, 2)
        rest = self.store.recall(**opts, page=token)["current"]
        self.assertEqual(first["matches"] + rest["matches"], all_cards["matches"])
        self.assertEqual(middle["matches"], rest["matches"][:1])
        self.assertEqual((rest["omitted_tasks"], rest["next_page"]), (0, None))
        for scan in (False, True):
            page = self.store.context(**opts, workspace=self.ws, semantic=True, for_use=True,
                                      page=token, full_scan=scan)
            self.assertEqual(rest, page)
        for change in (dict(strict=False), dict(require_match=False), dict(require_origin=False),
                       dict(version="v8"), dict(conditions="prod"), dict(query="Размер")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "restart"):
                self.store.recall(**(opts | change), page=token)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.with_review_scope("project").recall(**opts, page=token)
        for invalid in ("", True, "lex:first", "bad", token[:-1]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.store.recall(**opts, page=invalid)
        ProjectStore(self.project).remember("Новое решение", "Обновление")
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.recall(**opts, page=token)

    def test_recall_byte_cutoff_uses_last_emitted_task_even_if_a_claim_is_omitted(self):
        for i in range(5):
            self.store.remember(f"Большая {i}", "я" * 1300, observation="ю" * 1300, source="log",
                                version="sample", project_version="v9", conditions="unit")
        opts = dict(self.target, query="Большая", require_match=True)
        expected = self.store.context(**opts, workspace=self.ws, semantic=True, for_use=True, max_bytes=12288)
        first = self.store.recall(**opts, page="first")["current"]
        token = first.pop("next_page")
        self.assertEqual(first, expected)
        self.assertGreater(first["omitted_tasks"], 0)
        self.assertTrue(first["matches"][-1]["omitted_claims"])
        remaining = self.store.recall(**opts, page=token)["current"]
        complete = self.store.context(**opts, workspace=self.ws, semantic=True, for_use=True, max_bytes=65536)
        self.assertEqual([c["task_id"] for c in first["matches"] + remaining["matches"]],
                         [c["task_id"] for c in complete["matches"]])
        self.assertEqual((remaining["omitted_tasks"], remaining["next_page"]), (0, None))

    def test_partial_card_does_not_authorize_an_omitted_claim(self):
        opts = dict(kind="constraint", scope="engine", source=self.path, conditions="unit",
                    version="calibration-2", project_version="v9", expected_revision=0)
        task = self.store.publish_rule("long", "Проверка" * 100, self.ws, reason="Контроль", **opts)
        for fit in (True, False):
            page = self.store.context(self.path, self.ws, task_id=task["id"], max_bytes=2048, limit=1,
                                      for_use=True, require_match=True, require_origin=True,
                                      fit_compact=fit, **self.target)
            self.assertLessEqual(len(canonical(page).encode()), 2048)
            card, = expand_context(page)["matches"]
            self.assertEqual((card["claims"], card["omitted_claims"], card["truncated"]), ([], 1, True))
            self.assertNotIn("usable", card["rule"])
            self.assertNotIn("Проверка", canonical(page))

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_cli_mcp_and_python_recall_agree_for_all_modes(self):
        from mcp import Client, StdioServerParameters

        args = ["-B", "-P", "-m", "continuum_next", "--auto", "--home", str(self.project.home)]
        env = dict(PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTHONUTF8="1")
        cwd = self.project.location.root
        server = StdioServerParameters(command=sys.executable, args=[*args, "serve"], cwd=cwd, env=env)

        async def run():
            async with Client(server, mode="legacy", read_timeout_seconds=45) as client:
                for strict, origin, match in product((False, True), repeat=3):
                    query = dict(self.target, query=self.path, strict=strict, require_origin=origin,
                                 require_match=match, include_archive=False)
                    expected = self.store.recall(**query)["current"]
                    response = await client.call_tool("continuum_recall", query)
                    self.assertFalse(response.is_error, str(response.content)[:350])
                    self.assertEqual(response.structured_content["current"], expected)
                    cmd = [sys.executable, *args, "--json"]
                    if strict:
                        cmd.append("--strict")
                    cmd.extend(["recall", self.path, "--version", "v9", "--conditions", "unit", "--no-archive"])
                    if origin:
                        cmd.append("--require-origin")
                    if match:
                        cmd.append("--require-match")
                    raw = subprocess.check_output(cmd, cwd=cwd, env={**os.environ, **env}, timeout=30)
                    self.assertEqual(json.loads(raw)["current"], expected)

                query = dict(self.target, query="Счётчик", limit=1, require_match=True, page="first")
                cmd = [sys.executable, *args, "--json", "recall", "Счётчик", "--version", "v9",
                       "--conditions", "unit", "--limit", "1", "--require-match"]
                for step in range(3):
                    response = await client.call_tool("continuum_recall", query)
                    self.assertFalse(response.is_error, str(response.content)[:350])
                    reply = response.structured_content
                    extra = ["--page", query["page"]]
                    raw = subprocess.check_output(cmd + extra, cwd=cwd, env={**os.environ, **env}, timeout=30)
                    self.assertEqual(reply, json.loads(raw))
                    self.assertEqual(reply, self.store.recall(**query))
                    self.assertEqual("history" in reply, step == 0)
                    self.assertEqual("project" in reply, step == 0)
                    query["page"] = reply["current"]["next_page"]
                    self.assertEqual(bool(query["page"]), step < 2)

        asyncio.run(run())

    def test_no_truthy_coercion(self):
        for name in ("require_match", "require_origin"):
            for value in (1, "true", None):
                with self.assertRaisesRegex(ValueError, name):
                    self.store.recall(self.path, **{name: value})
        with self.assertRaisesRegex(ValueError, "require_origin"):
            self.store.brief(self.copy, self.ws, require_origin=0)
