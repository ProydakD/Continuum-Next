"""Автоматическое чтение и ручной повтор на временных журналах."""
import asyncio
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from continuum_next import Store
from continuum_next.archive import Archive
from continuum_next.embeddings import EncoderError
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.mempalace_import import import_drawers
from continuum_next.projects import resolve_project


TARGET = dict(version="build-7", conditions="staging")
PATH = "src/delivery/invoice.ts"
QUESTION = "Каков лимит доставки?"


class Retrieve(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.folder = self.root / "project"
        self.folder.mkdir()
        (self.folder / "package.json").write_text("{}", encoding="utf-8")
        self.project = resolve_project(self.folder, self.root / "profile")
        self.reader = ProjectStore(self.project, actor="reader")
        self.ws = self.reader.scope

    def note(self, number, **extra):
        options = dict(source=PATH, project_version=TARGET["version"], conditions=TARGET["conditions"],
                       version="instrument", observation=f"измерение {number}")
        return self.reader.remember("Лимит доставки", f"{number} кг", **(options | extra))["task_id"]

    def test_explicit_task_joint_history_and_plan_preserve_direct_answers(self):
        key = self.reader.create_task("Доставка", "Смета", "Проверить", self.ws, version="build-7")["id"]
        self.reader.claim_task(key, self.ws, expected_revision=1)
        entries = []
        for name, parents in (("cost", []), ("rate", ["cost"]), ("tax", ["cost"])):
            entries.append(dict(kind="claim", id=name, requires=parents, text=f"значение {name}"))
            entries.append(dict(kind="evidence", id="obs." + name, claim=name, stance="supports",
                                source=PATH, text="расчёт", version="meter", conditions="staging"))
        self.reader.checkpoint_task(key, "Сверить", "Посчитано", self.ws, entries=entries, expected_revision=2)
        before = self.reader.audit(self.ws)
        target = dict(task_id=key, **TARGET)
        brief = self.reader.retrieve(self.ws, **target)
        self.assertEqual(brief["route"], "brief")
        self.assertEqual(brief["result"], self.reader.brief(key, self.ws, strict=True, require_origin=True, **TARGET))
        ids = ["tax", "rate"]
        joint = self.reader.retrieve(self.ws, claim_ids=ids, **target)
        self.assertEqual(joint["route"], "select")
        self.assertEqual(joint["target"]["claim_ids"], ids)
        self.assertEqual(joint["result"], self.reader.select(key, ids, self.ws, joint=True, **TARGET))
        self.assertTrue(joint["result"]["joint"]["usable"])
        self.assertEqual([x["id"] for x in joint["result"]["basis"]], ["cost"])
        blocked = self.reader.retrieve(self.ws, task_id=key, claim_ids=ids, version="build-7", conditions="prod")
        self.assertFalse(blocked["result"]["joint"]["usable"])
        self.assertNotIn("значение", canonical(blocked))
        diff = dict(task_id=key, from_revision=2, to_revision=3)
        history = self.reader.retrieve(self.ws, **diff)
        self.assertEqual(history["route"], "task_diff")
        self.assertEqual(history["result"], self.reader.task_diff(workspace=self.ws, **diff))
        pinned = self.reader.retrieve(self.ws, task_id=key, revision=2)
        self.assertEqual(pinned["route"], "handoff")
        self.assertEqual(pinned["result"], self.reader.handoff(key, self.ws, revision=2))
        for budget in (0, 3):
            plan = self.reader.retrieve(self.ws, max_checks=budget, **TARGET)
            self.assertEqual(plan["route"], "recheck_plan")
            self.assertEqual(plan["result"], self.reader.recheck_plan(self.ws, strict=True, max_checks=budget, **TARGET))
        self.assertEqual(self.reader.audit(self.ws), before)

    def test_questions_accompany_structured_reads_without_changing_targets(self):
        task = self.note(9)
        target = dict(task_id=task, **TARGET)
        cases = [
            ("brief", f"Что сейчас известно по задаче {task}?", target),
            ("brief", "Please re-check progress.", target),
            ("brief", "Which findings apply (if any)?", target),
            ("select", "Can I rely on this finding?", dict(claim_ids=["note"], **target)),
            ("select", "Which claim failed?", dict(claim_ids=["note"], **target)),
            ("select", "Do these claims still apply?", dict(claim_ids=["note"], **target)),
            ("select", "А для этой среды?", dict(target, conditions="prod", claim_ids=["note"])),
            ("handoff", "Show the saved revision", dict(task_id=task, revision=2)),
            ("task_diff", "Что изменилось в выводах?", dict(from_revision=2, to_revision=3, **target)),
            ("task_diff", "Compare revision 2 to revision 3", dict(from_revision=2, to_revision=3, **target)),
            ("recheck_plan", "Which checks should I run first?", dict(max_checks=1, **TARGET)),
            ("recheck_plan", "Suggest checks for our budget", dict(max_checks=1, **TARGET)),
        ]
        before = self.reader.audit(self.ws)
        for route, question, fields in cases:
            for mode in ("auto", route):
                with self.subTest(question=question, mode=mode):
                    plain = self.reader.retrieve(self.ws, mode=mode, **fields)
                    reply = self.reader.retrieve(self.ws, mode=mode, query=question, **fields)
                    self.assertEqual(reply["route"], route)
                    self.assertEqual(reply, plain)
        self.assertEqual(self.reader.audit(self.ws), before)

    def test_question_with_a_second_address_cannot_override_a_task(self):
        task, other = self.note(9), self.note(12)
        for question in (f"Продолжи задачу {other}", r"Check other\report.txt", "What did read(key) return?",
                         "Есть ли результат для Parser.read()?", "Check `old_name`", "other.js",
                         "Проверь load ()", "Is load\t(count) still valid?", "Show .gitignore"):
            with self.subTest(question=question):
                fields = dict(task_id=task, query=question, **TARGET)
                reply = self.reader.retrieve(self.ws, **fields)
                self.assertEqual(reply["route"], "clarify")
                self.assertEqual(reply["conflicts"], ["query"])
                self.assertIsNone(reply["result"])
                with self.assertRaisesRegex(ValueError, "incompatible fields"):
                    self.reader.retrieve(self.ws, mode="brief", **fields)

    def test_local_ids_in_a_question_must_agree_with_the_request(self):
        task = self.note(9)
        for key in ("cost", "price", "fee-", "fee."):
            self.reader.publish_rule(key, "Сверять цены", self.ws, kind="constraint", scope="delivery",
                                     source=PATH, conditions="staging", version="meter", project_version="build-7",
                                     expected_revision=0, reason="расчёт")
        requests = [
            ("select", dict(task_id=task, claim_ids=["note"]), "вывод note",
             ("Can I use claim p2?", "Проверь вывод cost", "p2", "claim=tax", "Проверь вывод «cost»",
              "Проверь вывод: cost", "Is claim cost applicable?", "Check claim cost in staging",
              "Check claim note in prod", "Проверь вывод note в prod", "Check conditions: prod",
              "Проверь условия: prod", "version: 8", "Use version 8", "cost", "Check this claim cost",
              "Check claim note and cost", "Check claim note in prod now", "Check conditions prod",
              "Проверь условия prod", "Check claim note for prod", "Проверь вывод note для prod")),
            ("rule_trace", dict(key="cost"), "Check rule cost",
             ("key=price", "Проверь правило price", "Check rule origin", 'Check rule "price"',
              "Is rule price active?", "Check rule price in staging", "Check rule 'price'",
              "Check this rule price", "price?", "Could the operator check rule price?",
              "Check the other rule price", "Verify the current rule price in staging",
              "Can I use the price rule?", "Проверь цену по price",
              "Does the fee- rule apply?", "Does the fee. rule apply?")),
            ("handoff", dict(task_id=task, revision=2), "Show revision 2",
             ("Revision: 3", "Покажи ревизию 3", "Show revision 3")),
        ]
        for route, fields, same, other in requests:
            for mode in ("auto", route):
                args = dict(mode=mode, **fields)
                if route != "handoff":
                    args.update(TARGET)
                self.assertEqual(self.reader.retrieve(self.ws, query=same, **args),
                                 self.reader.retrieve(self.ws, **args))
                for query in other:
                    with self.subTest(mode=mode, query=query):
                        if mode == "auto":
                            reply = self.reader.retrieve(self.ws, query=query, **args)
                            self.assertEqual(reply["route"], "clarify")
                            self.assertIsNone(reply["result"])
                        else:
                            with self.assertRaisesRegex(ValueError, "incompatible fields"):
                                self.reader.retrieve(self.ws, query=query, **args)

    def test_question_cannot_drop_a_contested_member_of_a_named_list(self):
        task = self.reader.create_task("Трудозатраты", "Смета", "Проверка", self.ws, version="build-7")["id"]
        self.reader.claim_task(task, self.ws, expected_revision=1)
        entries = [dict(kind="claim", id=name, text=name) for name in ("hours", "expenses")]
        for name, stance in (("hours", "supports"), ("expenses", "supports"), ("expenses", "contradicts")):
            entries.append(dict(kind="evidence", id=name + "." + stance, claim=name, stance=stance,
                                source=PATH, text="замер", version="meter", conditions="staging"))
        self.reader.checkpoint_task(task, "Сверить", "Есть спор", self.ws, entries=entries, expected_revision=2)
        fields = dict(task_id=task, **TARGET)
        pair = ["hours", "expenses"]
        before = self.reader.audit(self.ws)
        single = self.reader.retrieve(self.ws, claim_ids=["hours"], **fields)
        self.assertTrue(single["result"]["joint"]["usable"])
        both = self.reader.retrieve(self.ws, claim_ids=pair, **fields)
        self.assertEqual(both["status"], "blocked")
        for query in ("Check both claims hours and expenses", "Are these claims hours, expenses compatible?",
                      "Проверь выводы hours и expenses", "Проверь оба вывода expenses и hours",
                      "Is the expenses claim still valid?", "Сверь hours вместе с expenses"):
            with self.subTest(query=query):
                reply = self.reader.retrieve(self.ws, query=query, claim_ids=["hours"], **fields)
                self.assertEqual(reply["reason"], "conflicting_fields")
                self.assertIsNone(reply["result"])
                with self.assertRaisesRegex(ValueError, "incompatible fields"):
                    self.reader.retrieve(self.ws, mode="select", query=query, claim_ids=["hours"], **fields)
                self.assertEqual(self.reader.retrieve(self.ws, query=query, claim_ids=pair, **fields), both)
        self.assertEqual(self.reader.audit(self.ws), before)

    def test_question_cannot_swap_version_and_environment_with_the_same_spelling(self):
        task = self.note(9, project_version="prod")
        target = dict(task_id=task, claim_ids=["note"], version="prod", conditions="staging")
        selected = self.reader.retrieve(self.ws, **target)
        self.assertTrue(selected["result"]["joint"]["usable"])
        self.assertEqual(self.reader.retrieve(self.ws, **(target | {"conditions": "prod"}))["status"], "blocked")
        for query in ("Check conditions prod", "Проверь условия prod", "Check environment prod", "Check environment A",
                      "Check version staging", "Can I use this in prod?", "Is it valid under prod?"):
            with self.subTest(query=query):
                reply = self.reader.retrieve(self.ws, query=query, **target)
                self.assertEqual(reply["reason"], "conflicting_fields")
                self.assertIsNone(reply["result"])
        for query in ("Check version prod", "Check environment staging", "Does this apply in staging?"):
            self.assertEqual(self.reader.retrieve(self.ws, query=query, **target), selected)

    def test_rule_trace_and_exact_source_report_lost_origin(self):
        args = dict(kind="constraint", scope="delivery", source=PATH, conditions="staging",
                    version="meter", project_version="build-7", expected_revision=0, reason="расчёт")
        old = self.reader.publish_rule("cost", "прежняя стоимость", self.ws, **args)
        self.reader.publish_rule("price", "старая цена", self.ws, origin_task=old["id"],
                                 origin_evidence="primary", **args)
        self.reader.retire_rule("cost", "Пересмотр", self.ws, expected_revision=1)
        trace = self.reader.retrieve(self.ws, key="price", **TARGET)
        self.assertEqual(trace["route"], "rule_trace")
        self.assertEqual(trace["result"], self.reader.rule_trace("price", self.ws, strict=True, **TARGET))
        self.assertEqual(trace["result"]["steps"][-1]["reasons"], ["retired"])
        for question in ("Why was this rule withdrawn?", "Why did the delivery rule change?",
                         "Show how the current rule became invalid", "Is the rule active?",
                         "Why is this rule still active?", "Is this rule active in staging?"):
            self.assertEqual(self.reader.retrieve(self.ws, query=question, key="price", **TARGET), trace)
        response = self.reader.retrieve(self.ws, query=PATH, **TARGET)
        self.assertEqual(response["route"], "next_step")
        self.assertEqual(response["result"]["warnings"][0]["origin_issue"]["reason"], "retired")
        self.assertNotIn("старая цена", canonical(response))

    def test_exact_address_and_manual_read_are_not_interchangeable(self):
        task = self.note(17)
        for query in (PATH, PATH.replace("/", "\\")):
            args = dict(query=query, **TARGET)
            response = self.reader.retrieve(self.ws, **args)
            self.assertEqual(response["route"], "next_step")
            self.assertTrue(response["target"]["target_only"])
            self.assertEqual(response["result"], self.reader.next_step(self.ws, target_only=True, **args))
            self.assertEqual(response["result"]["task"]["task_id"], task)
        recall = self.reader.retrieve(self.ws, query=PATH, mode="recall", **TARGET)
        self.assertEqual(recall["route"], "recall")
        self.assertEqual(recall["result"], self.reader.recall(PATH, strict=True, require_origin=True,
                                                             require_match=True, include_archive=False,
                                                             page="first", **TARGET))
        absent = self.reader.retrieve(self.ws, query="src/other/invoice.ts", **TARGET)
        self.assertEqual(absent["result"]["match_status"], "insufficient")
        self.assertNotIn("17 кг", canonical(absent))
        combined = self.reader.retrieve(self.ws, query=PATH, include_archive=True, **TARGET)
        self.assertEqual(combined["route"], "clarify")
        self.assertEqual(combined["conflicts"], ["include_archive"])

    def test_missing_target_never_confirms_an_environment(self):
        key = self.note(8)
        self.note(9, conditions="canary")
        for fields in (dict(query=QUESTION, version="build-7"), dict(query=PATH, conditions="staging"),
                       dict(task_id=key, claim_ids=["note"]), dict(task_id=key), dict(key="cost"), {}):
            with self.subTest(fields=fields):
                reply = self.reader.retrieve(self.ws, **fields)
                self.assertEqual(reply["route"], "clarify")
                self.assertTrue(reply["missing"])
                self.assertIsNone(reply["result"])
                self.assertNotIn("кг", canonical(reply))
        empty = self.reader.retrieve(self.ws, query=QUESTION, mode="archive_search")
        self.assertEqual(empty["status"], "unavailable")
        self.assertIsNone(empty["result"])
        self.assertIsNone(empty["next_page"])

    def test_explicit_id_is_never_replaced_by_a_different_hit(self):
        task = self.note(3)
        self.note(10)
        for request in (dict(task_id=task), dict(query=task), dict(query=task, task_id=task)):
            reply = self.reader.retrieve(self.ws, **request, **TARGET)
            self.assertEqual(reply["route"], "brief")
            self.assertEqual(reply["result"]["task"]["task_id"], task)
        unknown = self.reader.retrieve(self.ws, task_id="0" * 32, **TARGET)
        self.assertEqual(unknown["status"], "not_found")
        self.assertIsNone(unknown["result"])
        conflict = self.reader.retrieve(self.ws, task_id=task, query="other/file.ts", **TARGET)
        self.assertEqual(conflict["route"], "clarify")
        self.assertIn("query", conflict["conflicts"])
        self.assertIsNone(conflict["result"])
        fixed = Store(self.project.db, scope=self.ws)
        with self.assertRaises(PermissionError):
            fixed.retrieve("another", task_id=task, **TARGET)
        for options in (dict(mode="remember"), dict(mode="recall", task_id=task),
                        dict(mode="brief", query=PATH), dict(mode="context", task_id=task),
                        dict(task_id=task, claim_ids=[]), dict(limit=True), dict(max_bytes=24577),
                        dict(strict=False), dict(require_origin=False), dict(require_match=False)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.reader.retrieve(self.ws, **options, **TARGET)

    def test_exact_address_does_not_authorize_an_independent_decision(self):
        task = self.reader.create_task("Доставка", "Смета", "Проверка", self.ws, version="build-7")["id"]
        self.reader.claim_task(task, self.ws, expected_revision=1)
        entries = [dict(kind="claim", id="invoice", text="спорная цена"),
                   dict(kind="claim", id="other", text="посторонний вывод")]
        for key, source, stance in (("invoice", PATH, "supports"), ("invoice", PATH, "contradicts"),
                                    ("other", "src/other.ts", "supports")):
            entries.append(dict(kind="evidence", id=key + "." + stance, claim=key, stance=stance,
                                source=source, version="meter", conditions="staging", text="наблюдение"))
        self.reader.checkpoint_task(task, "Сверить", "Расчёт", self.ws, entries=entries, expected_revision=2)
        response = self.reader.retrieve(self.ws, query=PATH, **TARGET)
        self.assertIn("contested", canonical(response))
        for value in ("спорная цена", "посторонний вывод", '"action":"use"'):
            self.assertNotIn(value, canonical(response))
        self.assertEqual(response["status"], "blocked")

    def test_joint_over_budget_replays_with_refs_and_never_splits_the_decision(self):
        task = self.note(42, observation="🎯" * 1400)
        request = dict(task_id=task, claim_ids=["note"], **TARGET)
        reply = self.reader.retrieve(self.ws, max_bytes=4096, **request)
        self.assertLessEqual(len(canonical(reply).encode()), 4096)
        self.assertEqual(reply["status"], "partial")
        self.assertEqual(reply["fallback"], "evidence_refs")
        self.assertIsNone(reply["next_page"])
        target = reply["target"].copy()
        self.assertEqual(target, dict(request, workspace=self.ws, strict=True, require_origin=True,
                                      joint=True, evidence_mode="refs", page="first"))
        target["ids"] = target.pop("claim_ids")
        expected = self.reader.select(**target)
        self.assertTrue(reply["result"]["live"])
        self.assertEqual(reply["result"]["snapshot"], expected["snapshot"])
        self.assertEqual(reply["result"], expected)
        self.assertNotIn("🎯", canonical(reply))
        with self.assertRaisesRegex(ValueError, "max_bytes"):
            self.reader.retrieve(self.ws, task_id=task, revision=3, max_bytes=2048)

    def test_source_pagination_advances_only_with_the_outer_marker(self):
        task = self.reader.create_task("Счёт", "Проверить", "Повторить", self.ws, version="build-7")["id"]
        self.reader.claim_task(task, self.ws, expected_revision=1)
        entries = []
        for number in range(10):
            key = f"charge{number}"
            entries.append(dict(kind="claim", id=key, text="сумма " + str(number) * 200))
            entries.append(dict(kind="evidence", id="obs." + key, claim=key, stance="supports",
                                source=PATH, text="расчёт", version="meter", conditions="staging"))
        self.reader.checkpoint_task(task, "Сверить", "Расчёт", self.ws, entries=entries, expected_revision=2)
        args = dict(query=PATH, **TARGET, max_bytes=4096)
        wide = self.reader.retrieve(self.ws, query=PATH, **TARGET, max_bytes=24576)
        self.assertIsNone(wide["next_page"])
        self.assertEqual(len(wide["result"]["decisions"]), 10)
        page = "first"
        found = []
        for _ in range(10):
            reply = self.reader.retrieve(self.ws, page=page, **args)
            self.assertLessEqual(len(canonical(reply).encode()), 4096)
            self.assertEqual(reply["route"], "next_step")
            packet = reply["result"]
            self.assertTrue(packet["decisions"])
            found.extend(row["claim"] for row in packet["decisions"])
            if page == "first":
                self.assertTrue(reply["next_page"])
                with self.assertRaisesRegex(ValueError, "restart"):
                    self.reader.retrieve(self.ws, page=packet["next_page"], **args)
            page = reply["next_page"]
            if not page:
                break
        self.assertIsNone(page)
        self.assertEqual(found, [f"charge{i}" for i in range(10)])

    def test_only_one_bound_archive_is_read_and_never_used_as_a_decision(self):
        source = self.root / "notes.json"
        source.write_text(canonical([dict(wing="book", id=str(i), room="ship", content=f"quartz {i}")
                                     for i in range(3)]), encoding="utf-8")
        profile = self.project.home
        destination = profile / "archives" / "notes.sqlite3"
        options = dict(wing="book", workspace="book", target=destination, working_db=self.project.db)
        preview = import_drawers(source, **options)
        import_drawers(source, apply=True, expected_sha256=preview["sha256"], **options)
        row = dict(wing="book", group="notes", key="notes", verified=3,
                   dbsha=sha256(destination.read_bytes()).hexdigest())
        catalog = destination.parent / "catalog.json"
        catalog.write_text(canonical(dict(schema=1, projects=[row])), encoding="utf-8")
        (profile / "dist").mkdir()
        (profile / "dist" / "catalog.sha256").write_text(sha256(catalog.read_bytes()).hexdigest(), encoding="ascii")
        (profile / "bindings").mkdir()
        binding = profile / "bindings" / (self.project.identity + ".json")
        binding.write_text(canonical(dict(schema=1, wings=["book", "other"])), encoding="utf-8")
        reader = ProjectStore(resolve_project(self.folder, profile))
        options = dict(mode="archive_search", query="quartz", limit=1)
        self.assertIn("wing", reader.retrieve(self.ws, **options)["missing"])
        self.assertEqual(reader.retrieve(self.ws, wing="outside", **options)["status"], "unavailable")
        direct = Archive(reader.project)
        page = cursor = "first"
        seen = set()
        for _ in range(3):
            reply = reader.retrieve(self.ws, wing="book", page=page, **options)
            self.assertEqual(reply["route"], "archive_search")
            packet = direct.search("book", "quartz", limit=1, page=cursor)
            self.assertEqual(reply["result"], packet)
            self.assertFalse(packet["usable"])
            self.assertEqual(packet["action"], "recheck")
            seen.add(packet["matches"][0]["task_id"])
            page, cursor = reply["next_page"], packet["next_page"]
        self.assertEqual(len(seen), 3)
        self.assertIsNone(page)
        self.assertFalse(self.project.db.exists())

    def test_outer_cursor_pins_inputs_reader_and_snapshot(self):
        for number in range(3):
            self.note(number)
        args = dict(query=QUESTION, limit=1, **TARGET)
        first = self.reader.retrieve(self.ws, **args)
        page = first["next_page"]
        self.assertTrue(page)
        for change in (dict(mode=first["route"]), dict(query="Лимит экспорта"),
                       dict(version="build-8"), dict(conditions="canary"), dict(limit=2),
                       dict(max_bytes=8192), dict(page=page[:-1]), dict(include_archive=True)):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "restart"):
                self.reader.retrieve(self.ws, **(args | dict(page=page) | change))
        for reader in (self.reader.with_review_scope("project"), ProjectStore(self.project, strict=True),
                       ProjectStore(self.project, encoder_dir=self.root / "other")):
            with self.assertRaisesRegex(ValueError, "restart"):
                reader.retrieve(self.ws, page=page, **args)
        self.note(4)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.reader.retrieve(self.ws, page=page, **args)

    def test_encoder_fallback_preserves_order_guards_and_restarts_after_a_mode_change(self):
        for number in range(3):
            self.note(number, conditions="canary" if number == 1 else "staging")
        project = ProjectStore(self.project, encoder_dir=self.root / "model")
        fixed = Store(self.project.db, encoder_dir=self.root / "model")
        for reader, mode in ((project, "recall"), (fixed, "context")):
            args = dict(query=QUESTION, mode=mode, limit=1, **TARGET)
            with self.subTest(mode=mode), patch("continuum_next.embeddings.load") as load:
                model = load.return_value
                model.fingerprint = "a" * 64
                model.encode.return_value = b"\0" * (384 * 4)
                model.similarity.return_value = 0.1
                first = reader.retrieve(self.ws, **args)
                self.assertIsNone(first["fallback"])
                load.side_effect = EncoderError("missing")
                with self.assertRaisesRegex(ValueError, "restart"):
                    reader.retrieve(self.ws, page=first["next_page"], **args)
                restart = reader.retrieve(self.ws, **args)
                load.side_effect = AssertionError("must continue without the encoder")
                seen = set()
                for _ in range(3):
                    self.assertIn("encoder", str(restart["fallback"]))
                    result = restart["result"]
                    card, = result.get("current", result)["matches"]
                    seen.add(card["task_id"])
                    self.assertNotIn("1 кг", canonical(card))
                    if restart["next_page"] is None:
                        break
                    restart = reader.retrieve(self.ws, page=restart["next_page"], **args)
                self.assertEqual(len(seen), 3)
                self.assertIsNone(restart["next_page"])

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_real_stdio_and_cli_match_python_for_both_profiles(self):
        from mcp import Client, StdioServerParameters

        key = self.note(17)
        self.note(18)
        args = ["-B", "-P", "-X", "utf8", "-m", "continuum_next"]
        env = dict(PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTHONUTF8="1")
        target = ["--version", "build-7", "--conditions", "staging"]

        async def run(reader, profile):
            options = [*args, *profile]
            config = StdioServerParameters(command=sys.executable, args=[*options, "serve"], cwd=self.folder, env=env)
            async with Client(config, mode="legacy", read_timeout_seconds=45) as client:
                tools = {item.name: item for item in (await client.list_tools()).tools}
                self.assertTrue(tools["continuum_retrieve"].annotations.read_only_hint)
                requests = [
                    (dict(query=QUESTION, limit=1, **TARGET), [QUESTION, "--limit", "1", *target]),
                    (dict(task_id=key, claim_ids=["note"], **TARGET), ["--task", key, "--claim", "note", *target]),
                    (dict(query="Какие есть выводы?", task_id=key, **TARGET),
                     ["Какие есть выводы?", "--task", key, *target]),
                    (dict(query=PATH), [PATH]),
                ]
                for fields, extra in requests:
                    expected = reader.retrieve(self.ws, **fields)
                    result = await client.call_tool("continuum_retrieve", fields)
                    self.assertFalse(result.is_error, str(result.content)[:350])
                    self.assertEqual(result.structured_content, expected)
                    self.assertLessEqual(len(canonical(expected).encode()), 24576)
                    command = [sys.executable, *options, "--json", "retrieve", *extra]
                    raw = subprocess.check_output(command, cwd=self.folder, env={**os.environ, **env}, timeout=30)
                    self.assertEqual(json.loads(raw), expected)
                    if cursor := expected["next_page"]:
                        requests.append((dict(fields, page=cursor), [*extra, "--page", cursor]))
                raw = subprocess.check_output([sys.executable, *options, "retrieve", PATH, *target],
                                              cwd=self.folder, env={**os.environ, **env}, timeout=30)
                readable = raw.decode("utf-8")
                for value in ("next_step", "build-7", "staging", "кг"):
                    self.assertIn(value, readable)

        asyncio.run(run(self.reader, ["--auto", "--home", str(self.project.home)]))
        asyncio.run(run(Store(self.project.db), ["--db", str(self.project.db), "--workspace", self.ws]))
