import json
from pathlib import Path
import tempfile
import unittest

from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical


def report(key="count", **fields):
    return {"kind": "evidence", "id": "test-" + key, "claim": key, "source": "fixture/line:19",
            "text": "Пересчитаны позиции", "conditions": "local", "stance": "supports", **fields}


def attempt():
    return {"kind": "attempt", "id": "cache-check", "hypotheses": ["cache"], "seconds": 12, "cost": 3,
            "version": "v1", "conditions": "local", "text": "Повторить после сброса кэша",
            "status": "refuted", "source": "fixture/log:45", "result": "Дефект сохраняется",
            "retry_when": "После изменения алгоритма"}


class ActiveMemory(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Store(Path(scratch.name) / "state.db", actor="tester")
        self.old = self.store.create_task("Первый экспорт", "Проверка строк", "Получить файл",
                                          version="v1", request_key="first")["id"]
        self.store.claim_task(self.old, expected_revision=1)
        self.store.checkpoint_task(self.old, "Перепроверить", "Данные загружены", expected_revision=2,
                                   release=False, entries=[
            {"kind": "claim", "id": "count", "text": "16 строк"},
            report(version="manifest:1"),
            {"kind": "claim", "id": "accept", "text": "Сверка успешна", "requires": ["count"]},
            report("accept", source="fixture/acceptance"),
            {"kind": "claim", "id": "cache", "text": "Ошибка кэша", "alternatives": ["count"]},
            attempt(),
        ])

    def test_text_separates_query_task_project_and_source_versions(self):
        from continuum_next.display import render_context

        self.store.checkpoint_task(self.old, "Далее", "Результат", expected_revision=3, entries=[
            {"kind": "claim", "id": "second", "text": "Новое правило"},
            report("second", source="new", conditions="prod", project_version="v2", version="build-7")])
        packet = self.store.context(task_id=self.old, conditions="prod", version="v2", for_use=True)
        text = render_context(packet)
        for label in ("Цель: проект v2 · условия prod", "версия задачи v1 (different)",
                      "проект замера v2", "версия источника build-7", "условия prod", "second [доступно]"):
            self.assertIn(label, text)
        self.assertNotIn("16 строк", text)
        self.assertNotIn("Ошибка кэша", text)

    def test_scoped_context_prefers_links_and_matches_both_directions(self):
        target = self.store.create_task("Проверить выгрузку", "новая версия", "найти случаи",
                                        version="v2", related=[self.old])["id"]
        other = self.store.create_task("Сверка", "Сверка", "подтвердить", version="v2")["id"]
        foreign = self.store.create_task("Сверка", "закрытая информация", "внутри", "foreign", version="v2")["id"]
        result = self.store.context("СВЕРКА", task_id=target, conditions="local")
        self.assertEqual([r["task_id"] for r in result["matches"]], [target, self.old, other])
        self.assertNotIn(foreign, str(result))
        old = result["matches"][1]
        self.assertEqual((old["relation"], old["version_fit"]), ("linked", "different"))
        self.assertEqual([c["usable"] for c in old["claims"]], [False] * 3)
        self.assertEqual(old["attempts"][0]["guidance"], "version_changed")
        self.assertEqual(self.store.context(task_id=self.old)["matches"][1]["task_id"], target)
        with self.assertRaises(PermissionError):
            Store(self.store.path, scope="foreign").context("Сверка")
        with self.assertRaises(KeyError):
            self.store.create_task("x", "y", "z", related=[foreign])
        with self.assertRaises(ConflictError):
            self.store.create_task("Первый экспорт", "Проверка строк", "Получить файл", version="v2",
                                   request_key="first")

    def test_primary_sources_failures_dependencies_and_delta(self):
        first = self.store.context("Сверка", version="v1", conditions="local")
        card = first["matches"][0]
        self.assertEqual([c["id"] for c in card["claims"]], ["count", "accept", "cache"])
        self.assertEqual([c["usable"] for c in card["claims"]], [True, True, False])
        self.assertEqual(card["claims"][0]["evidence"][0]["source"], "fixture/line:19")
        self.assertEqual(card["attempts"][0]["guidance"], "avoid_repeat")
        self.assertEqual(card["attempts"][0]["cost"], 3)
        self.store.verify_source(self.old, "test-count", version="manifest:2", conditions="local",
                                 reason="Новое содержимое", expected_revision=3)
        later = self.store.context(task_id=self.old, conditions="local", since=first["cursor"])
        card = later["matches"][0]
        self.assertEqual(card["changes"]["verifications"], ["test-count"])
        self.assertEqual(card["changes"]["after_revision"], 3)
        self.assertEqual(card["claims"][0]["state"], "stale")
        self.assertFalse(card["claims"][0]["evidence"][0]["active"])
        self.assertEqual(card["claims"][1]["state"], "needs_revalidation")
        self.assertFalse(card["claims"][1]["usable"])
        self.assertEqual(self.store.context("log", version="v1", conditions="remote")["matches"][0][
            "attempts"][0]["guidance"], "conditions_changed")
        self.store.checkpoint_task(self.old, "проверить", "другой стенд", expected_revision=4,
                                   entries=[{"kind": "withdraw", "target": "cache-check", "reason": "стенд"}])
        final = self.store.context("log", since=later["cursor"])["matches"][0]
        self.assertEqual(final["attempts"][0]["guidance"], "withdrawn")
        self.assertEqual(final["changes"]["withdrawn"], ["cache-check"])
        self.assertEqual(first["matches"][0]["claims"][0]["state"], "supported")

    def test_delta_links_to_event_cursor_across_interleaved_tasks(self):
        task = self.store.create_task("Other", "Read", "Check")["id"]
        self.store.claim_task(task, expected_revision=1)
        cursor = self.store.context(task_id=task)["cursor"]
        self.store.checkpoint_task(task, "Continue", "Batch", expected_revision=2, entries=[
            {"kind": "claim", "id": f"part{i}", "text": "Draft"} for i in range(10)])
        for scan in (False, True):
            context = self.store.context(task_id=task, since=cursor, full_scan=scan)
            changes = context["matches"][0]["changes"]
            self.assertTrue(changes["read_history"])
            self.assertEqual(changes["after_revision"], 2)
            self.assertEqual(changes["after_seq"], cursor)
            self.assertNotEqual(cursor, 2)
            page = self.store.changes(changes["after_seq"], task_id=task)
            self.assertEqual([event["revision"] for event in page["events"]], [3])

    def test_no_unknown_version_or_conditions_silently_admitted(self):
        result = self.store.context("пересчитаны", conditions="other", version="v1")
        self.assertFalse(any(c["usable"] for c in result["matches"][0]["claims"]))
        self.assertIn("prerequisite", result["matches"][0]["claims"][1]["reasons"])
        task = self.store.create_task("Выгрузка", "CSV", "сверить")["id"]
        self.store.claim_task(task, expected_revision=1)
        self.store.finish_task(task, "Готово", expected_revision=2, conclusions=["count"], entries=[
            {"kind": "claim", "id": "count", "text": "Шестнадцать"}, report()])
        unknown = self.store.context("Выгрузка", version="v2")["matches"][0]
        self.assertEqual(unknown["status"], "done")
        self.assertEqual(unknown["version_fit"], "unknown")
        self.assertFalse(unknown["claims"][0]["usable"])
        self.assertEqual(self.store.context("нетсовпадений")["matches"], [])

    def test_limits_do_not_split_dependencies_or_alternatives(self):
        self.store.checkpoint_task(self.old, "Далее", "Наблюдения", expected_revision=3, entries=[
            report("cache", text="ы" * 1400, stance="contradicts"),
            {"kind": "claim", "id": "independent", "text": "Сверка"},
            report("independent", source="ok"),
        ])
        for i in range(7):
            self.store.create_task(f"Сверка {i}", "строки", "проверить")
        for size in (2048, 3200, 5000, 8192, 24576):
            result = self.store.context("Сверка", task_id=self.old, max_bytes=size, limit=3)
            self.assertLessEqual(len(canonical(result).encode()), size)
            self.assertTrue(result["truncated"])
            self.assertGreaterEqual(result["omitted_tasks"], 5)
            ids = {c["id"] for c in result["matches"][0]["claims"]}
            self.assertEqual("cache" in ids, "count" in ids)
            if "accept" in ids:
                self.assertIn("count", ids)
            if size == 2048:
                self.assertEqual(ids, {"independent"})
            if size == 24576:
                self.assertEqual(len(ids), 4)

    def test_input_boundaries_and_stable_order(self):
        self.assertEqual(self.store.context("экспорт"), self.store.context("экспорт"))
        for args in ({}, {"query": " "}, {"query": "экспорт", "limit": True},
                     {"query": "экспорт", "max_bytes": 100}, {"query": "экспорт", "since": 99}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.store.context(**args)
        for links in ([self.old, self.old], [self.old] * 17, "bad"):
            with self.assertRaises(ValueError):
                self.store.create_task("a", "b", "c", related=links)

    def test_conflict_classified_before_truncation(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        plan = json.loads((examples / "plan.json").read_bytes())
        first = json.loads((examples / "plan-observation.json").read_bytes())[0]
        second = first | {"id": "second", "outcome": "complete", "result": "16"}
        key = self.store.create_task("Спор", "Проверка", "Сверить", version="v1")["id"]
        self.store.claim_task(key, expected_revision=1)
        self.store.checkpoint_task(key, "Сверить", "Спор", expected_revision=2, entries=plan + [first, second])
        for size in (2048, 24576):
            card = self.store.context(task_id=key, conditions="export-16", max_bytes=size)["matches"][0]
            self.assertTrue(card["attempts"])
            self.assertTrue(all(r["guidance"] == "conflicting_observations" and not r["excludes"]
                                for r in card["attempts"]))

    def test_trimmed_notes_and_change_lists_are_marked(self):
        at = self.store.context(task_id=self.old)["cursor"]
        self.store.checkpoint_task(self.old, "x" * 410 + " STOP", "Заменили", expected_revision=3, entries=[
            {"kind": "verification", "target": "test-count", "version": "manifest:1",
             "verdict": "checked", "conditions": "local", "reason": "check"} for _ in range(9)])
        packet = self.store.context(task_id=self.old, since=at)
        self.assertTrue(packet["truncated"])
        card = packet["matches"][0]
        self.assertNotIn("next_step", card)
        self.assertIn("next_step_preview", card)
        self.assertTrue(card["changes"]["read_history"])
        self.assertEqual(card["changes"]["verifications_count"], 9)

    def test_oversized_attempt_cannot_hide_small_relevant_group(self):
        key = self.store.create_task("x", "y", "go", version="v1")["id"]
        self.store.claim_task(key, expected_revision=1)
        self.store.checkpoint_task(key, "go", "ok", expected_revision=2, entries=[
            {"kind": "claim", "id": "input", "text": "needle " + "x" * 850},
            report("input", source="audit"),
            attempt() | {"hypotheses": ["input"], "result": "!" * 1500, "status": "failed"},
        ])
        card = self.store.context("needle", conditions="local", version="v1", max_bytes=2048)["matches"][0]
        self.assertTrue(card["claims"][0]["usable"])
        self.assertTrue(card["truncated"])
        self.assertEqual(card["omitted_attempts"], 1)

    def test_completed_context_identifies_accepted_conclusions_not_just_supported_claims(self):
        self.store.finish_task(self.old, "Успех", expected_revision=3, conclusions=["accept"])
        card = self.store.context(task_id=self.old, conditions="local")["matches"][0]
        self.assertEqual(card["conclusions"], ["accept"])
        self.assertEqual([c["id"] for c in card["claims"] if c["usable"]], ["count", "accept"])
        self.store.reopen_task(self.old, "Заново", "Повторить", expected_revision=4)
        self.assertNotIn("conclusions", self.store.context(task_id=self.old)["matches"][0])
        self.store.claim_task(self.old, expected_revision=5)
        self.store.finish_task(self.old, "Без ответа", expected_revision=6, conclusions=[])
        self.assertEqual(self.store.context(task_id=self.old)["matches"][0]["conclusions"], [])

    def test_omission_counter_cannot_overflow_byte_budget(self):
        from continuum_next.context import assemble

        args = dict(workspace="lab", cursor=100, query="экспорт", focus=None, version=None,
                    conditions=chr(0x1f603) * 500, limit=1, max_bytes=3000, since=None)
        args["max_bytes"] = len(canonical(assemble([], **args)).encode())
        packet = self.store.handoff(self.old)
        with self.assertRaisesRegex(ValueError, "max_bytes"):
            assemble([packet] * 100, **args)
        args["max_bytes"] += 1
        result = assemble([packet] * 100, **args)
        self.assertEqual(result["omitted_tasks"], 100)
        self.assertLessEqual(len(canonical(result).encode()), args["max_bytes"])
