"""Исправление именно одной заметки, включая повторы и независимых читателей."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, store
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


ORIGINAL = dict(title="ClockTTL", text="30 мс", source="src/clock.py", conditions="linux",
                observation="trace=30", version="trace1", project_version="v1")
FIXED = {**ORIGINAL, "text": "30 секунд", "observation": "trace=30000ms"}
REASON = "Перепутаны единицы измерения"


class NoteCorrection(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.path, self.home = root / "orders", root / "profile"
        self.path.mkdir()
        self.project = resolve_project(self.path, self.home)
        self.store = ProjectStore(self.project, strict=True)
        self.ws = self.project.workspace

    def correct(self, original, replacement=FIXED):
        return self.store.correct_note(original["task_id"], expected_revision=original["revision"],
                                       reason=REASON, **replacement)

    def test_withdrawal_is_atomic_for_readers_and_preserves_history(self):
        key = self.store.remember(**ORIGINAL)["task_id"]
        reader = ProjectStore(self.project, strict=True)
        request = dict(task_id=key, expected_revision=3, reason="Замер на другом стенде")
        observed = []
        append = self.store._append

        def read_during_write(*args, **kwargs):
            task = append(*args, **kwargs)
            card, = reader.recall("ClockTTL", version="v1", conditions="linux")["current"]["matches"]
            observed.append((task["revision"], card["revision"], card["claims"][0]["action"]))
            return task

        with patch.object(self.store, "_append", side_effect=read_during_write):
            saved = self.store.withdraw_note(**request)
        self.assertEqual(observed, [(4, 3, "use"), (5, 3, "use"), (6, 3, "use")])
        self.assertEqual((saved["task_id"], saved["revision"], saved["repeated"]), (key, 6, False))
        current = reader.handoff(key, self.ws)
        self.assertNotIn("superseded_by", current["task"])
        for row in current["claims"] + current["evidence"]:
            self.assertEqual(row["withdrawal"]["reason"], request["reason"])
        self.assertEqual(reader.handoff(key, self.ws, revision=3)["claims"][0]["state"], "supported")
        options = dict(workspace=self.ws, task_id=key, version="v1", conditions="linux", for_use=True)
        context = reader.context(**options)
        self.assertEqual(context, reader.context(**options, full_scan=True))
        self.assertEqual(context["matches"][0]["claims"][0]["action"], "exclude")
        self.assertNotIn(ORIGINAL["text"], str(context))
        self.assertNotIn(request["reason"], str(context))
        replay = reader.remember(**ORIGINAL)
        self.assertEqual((replay["created"], replay["recorded_state"]), (False, "withdrawn"))
        self.assertEqual(reader.withdraw_note(**request), {**saved, "repeated": True})
        for change in (dict(reason="Другая причина"), dict(expected_revision=6)):
            with self.assertRaises(ConflictError):
                reader.withdraw_note(**(request | change))
        self.assertEqual(reader.audit(self.ws)["events"], 6)

    def test_withdrawal_rejects_invalid_requests_and_manual_tasks(self):
        key = self.store.remember("TTL", "Гипотеза")["task_id"]
        for revision, reason in ((True, REASON), (0, REASON), (3, " "), (3, "password=synthetic")):
            with self.assertRaises(ValueError):
                self.store.withdraw_note(key, expected_revision=revision, reason=reason)
        other = self.store.create_task("TTL", "Проверка", "Замер", self.ws)["id"]
        self.store.claim_task(other, self.ws, expected_revision=1)
        self.store.finish_task(other, "Готово", self.ws, expected_revision=2,
                               entries=[dict(kind="claim", id="note", text="Гипотеза")])
        for target, rev in ((key, 2), (other, 3)):
            with self.assertRaises(ConflictError):
                self.store.withdraw_note(target, expected_revision=rev, reason=REASON)
        self.assertEqual(self.store.audit(self.ws)["events"], 6)
        self.store.withdraw_note(key, expected_revision=3, reason=REASON)
        self.assertEqual(self.store.handoff(key, self.ws)["claims"][0]["state"], "withdrawn")

    def test_withdrawal_after_review_invalidates_required_origin(self):
        key = self.store.remember(**ORIGINAL)["task_id"]
        self.store.publish_rule("clock", "ClockTTL", self.ws, kind="business", scope="API",
                                source=ORIGINAL["source"], conditions="linux", version="trace1", reason="trace",
                                origin_task=key, origin_evidence="basis", expected_revision=0, require_origin=True)
        options = dict(version="v1", conditions="linux")
        self.assertTrue(self.store.rule_trace("clock", self.ws, **options)["usable_with_origin"])
        change = dict(workspace=self.ws, source=ORIGINAL["source"], conditions="linux",
                      reason="Повторная сверка", version="trace2")
        self.store.impact(**change, confirm=self.store.impact(**change)["digest"])
        with self.assertRaises(ConflictError):
            self.store.withdraw_note(key, expected_revision=3, reason=REASON)
        self.store.withdraw_note(key, expected_revision=4, reason=REASON)
        trace = self.store.rule_trace("clock", self.ws, **options)
        self.assertFalse(trace["usable_with_origin"])
        self.assertEqual(trace["steps"][-1]["reasons"], ["observation_withdrawn"])

    def test_withdrawal_rolls_back_after_index_update(self):
        key = self.store.remember(**ORIGINAL)["task_id"]
        before = self.store.audit(self.ws)
        append = self.store._append

        def interrupt(*args, **kwargs):
            task = append(*args, **kwargs)
            if task["status"] == "done":
                raise OSError("interrupted before commit")
            return task

        with patch.object(self.store, "_append", side_effect=interrupt), self.assertRaises(OSError):
            self.store.withdraw_note(key, expected_revision=3, reason=REASON)
        self.assertEqual(self.store.audit(self.ws), before)
        card, = self.store.recall("ClockTTL", version="v1", conditions="linux")["current"]["matches"]
        self.assertEqual((card["revision"], card["claims"][0]["action"]), (3, "use"))
        self.assertFalse(self.store.withdraw_note(key, expected_revision=3, reason=REASON)["repeated"])

    def test_concurrent_withdrawal_retries_and_correction_have_one_winner(self):
        key = self.store.remember(**ORIGINAL)["task_id"]
        barrier = Barrier(4)

        def submit(index):
            writer = ProjectStore(self.project, strict=True)
            barrier.wait(timeout=15)
            try:
                if index == 0:
                    return writer.correct_note(key, expected_revision=3, reason=REASON, **FIXED)
                return writer.withdraw_note(key, expected_revision=3, reason=REASON)
            except ConflictError:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            correction, *withdrawals = pool.map(submit, range(4))
        self.assertEqual(sum(bool(item) for item in withdrawals), 0 if correction else 3)
        self.assertEqual(sum(not item["repeated"] for item in withdrawals if item), 0 if correction else 1)
        self.assertEqual(self.store.audit(self.ws)["events"], 9 if correction else 6)
        old = self.store.handoff(key, self.ws)
        self.assertEqual(old["claims"][0]["state"], "withdrawn")
        self.assertEqual(old["task"].get("superseded_by"), correction["task_id"] if correction else None)

    def test_one_live_result_history_and_retries_after_another_correction(self):
        old = self.store.remember(**ORIGINAL)
        saved = self.correct(old)
        self.assertTrue(saved["created"])
        self.assertFalse(saved["repeated"])
        self.assertEqual((saved["corrected_task_id"], saved["corrected_revision"]), (old["task_id"], 6))
        reader = ProjectStore(self.project)
        before = reader.handoff(old["task_id"], self.ws, revision=3)
        self.assertEqual(before["claims"][0]["state"], "supported")
        self.assertNotIn("superseded_by", before["task"])

        result = reader.context(task_id=old["task_id"], workspace=self.ws, for_use=True, conditions="linux")
        previous, current = result["matches"]
        self.assertEqual(previous["superseded_by"], saved["task_id"])
        self.assertEqual(previous["claims"][0]["action"], "exclude")
        self.assertFalse(previous["claims"][0]["evidence"][0]["active"])
        self.assertNotIn(ORIGINAL["text"], str(result))
        self.assertNotIn(REASON, str(result))
        self.assertEqual((current["relation"], current["task_id"]), ("linked", saved["task_id"]))
        self.assertEqual(current["claims"][0]["text"], FIXED["text"])
        self.assertEqual(reader.handoff(old["task_id"], self.ws)["claims"][0]["withdrawal"]["reason"], REASON)

        third = self.correct(saved, {**FIXED, "text": "Ровно полминуты"})
        anchor = reader.audit(self.ws)
        retry = reader.correct_note(old["task_id"], expected_revision=3, reason=REASON, strict=True, **FIXED)
        self.assertEqual(retry, {**saved, "created": False, "repeated": True})
        for note, receipt in ((ORIGINAL, old), (FIXED, saved)):
            replay = reader.remember(**note)
            self.assertEqual((replay["created"], replay["task_id"], replay["recorded_state"]),
                             (False, receipt["task_id"], "withdrawn"))
        with self.assertRaises(ConflictError):
            self.correct(third, ORIGINAL)
        self.assertEqual(reader.audit(self.ws), anchor)

    def test_former_title_and_id_resolve_a_renamed_note_only_on_its_own_basis(self):
        previous = self.store.remember(**{**ORIGINAL, "title": "ClockDelay"})
        current = self.correct(previous, {**FIXED, "title": "Задержка", "source": "tests/timer"})
        options = dict(task_id=previous["task_id"], workspace=self.ws, for_use=True, require_match=True,
                       version="v1", conditions="linux", query="ClockDelay", explain=True)

        def replacement(expected, **changes):
            args = {**options, **changes}
            result = self.store.context(**args)
            self.assertEqual(result, self.store.context(**args, full_scan=True))
            old, updated = result["matches"][:2]
            self.assertEqual(old["claims"][0]["action"], "exclude")
            self.assertEqual((updated["relation"], updated["task_id"]), ("linked", expected["task_id"]))
            return updated

        card = replacement(current)
        self.assertEqual(card["explanation"]["match"], "replacement")
        self.assertEqual(card["claims"][0]["action"], "use")
        self.assertEqual(card["claims"][0]["evidence"][0]["source"], "tests/timer")
        for change in (dict(conditions="windows"), dict(version="v2"), dict(query="OtherDelay"),
                       dict(query="ClockDelay()"), dict(query=ORIGINAL["source"]), dict(query="not/matching.rs")):
            with self.subTest(change=change):
                self.assertEqual(replacement(current, **change)["claims"][0]["action"], "recheck")

        previous = self.store.remember(**{**ORIGINAL, "title": "DelayLimit"})
        current = self.correct(previous, {**FIXED, "title": "DelayLimit$"})
        neighbor = replacement(current, task_id=previous["task_id"], query="DelayLimit")
        self.assertEqual(neighbor["claims"][0]["action"], "recheck")

    def test_multiple_corrections_share_the_existing_note_without_hiding_it(self):
        common = self.store.remember(**FIXED)
        for i in range(7):
            saved = self.correct(self.store.remember(**{**ORIGINAL, "text": f"Ошибка {i}"}))
            self.assertEqual((saved["task_id"], saved["created"]), (common["task_id"], False))
        self.assertEqual(self.store.audit(self.ws)["tasks"], 8)
        self.store.rebuild_index(self.ws, staged=True)
        reader = ProjectStore(self.project)
        for query in ("ClockTTL", "src/clock.py"):
            opts = dict(version="v1", conditions="linux")
            card, = reader.recall(query, limit=1, require_match=True, **opts)["current"]["matches"]
            self.assertEqual((card["task_id"], card["claims"][0]["action"]), (common["task_id"], "use"))
            step = reader.next_step(self.ws, query=query, **opts)
            self.assertEqual(step["task"]["task_id"], common["task_id"])
            self.assertEqual(step, reader.next_step(self.ws, query=query, full_scan=True, **opts))
            ids = []
            page = "first"
            while page:
                options = dict(query=query, workspace=self.ws, for_use=True, page=page, limit=3, **opts)
                result = reader.context(**options)
                self.assertEqual(result, reader.context(**options, full_scan=True))
                ids.extend(card["task_id"] for card in result["matches"])
                page = result["next_page"]
            self.assertEqual((ids[0], len(ids), len(set(ids))), (common["task_id"], 8, 8))

    def test_correct_after_review_rechecks_existing_replacement_at_the_current_revision(self):
        old = self.store.remember(**ORIGINAL)
        replacement = {**FIXED, "version": "trace2"}
        existing = self.store.remember(**replacement)
        change = dict(workspace=self.ws, source=ORIGINAL["source"], conditions="linux",
                      reason="Новый замер", version="trace2")
        preview = self.store.impact(**change)
        self.store.impact(**change, confirm=preview["digest"])
        with self.assertRaises(ConflictError):
            self.correct(old, replacement)
        saved = self.correct({**old, "revision": 4}, replacement)
        self.assertEqual((saved["task_id"], saved["created"], saved["corrected_revision"]),
                         (existing["task_id"], False, 7))
        result = self.store.recall("ClockTTL", version="v1", conditions="linux")
        self.assertTrue(result["project"]["strict"])
        self.assertEqual([card["claims"][0]["action"] for card in result["current"]["matches"]],
                         ["use", "exclude"])

    def test_pagination_refuses_a_cursor_without_correction_ordering(self):
        self.correct(self.store.remember(**ORIGINAL))
        options = dict(query="ClockTTL", workspace=self.ws, limit=1, for_use=True)
        # У 2.7.4 в отпечатке страницы нет сведений о порядке исправлений.
        with patch.object(store.search_index, "has_corrections", return_value=False):
            token = self.store.context(**options, page="first")["next_page"]
        self.assertIsNotNone(token)
        for full_scan in (False, True):
            with self.assertRaisesRegex(ValueError, "restart"):
                self.store.context(**options, page=token, full_scan=full_scan)

    def test_corrected_proposal_still_needs_evidence(self):
        draft = self.store.remember("TTL", "30 миллисекунд")
        revised = self.correct(draft, dict(title="TTL", text="Вероятно, полминуты"))
        reader = ProjectStore(self.project)
        result = reader.recall("TTL", strict=True)
        self.assertTrue(result["project"]["strict"])
        current, previous = result["current"]["matches"]
        self.assertEqual((current["task_id"], current["claims"][0]["action"]), (revised["task_id"], "recheck"))
        self.assertNotIn("text", current["claims"][0])
        self.assertEqual(previous["superseded_by"], revised["task_id"])

    def test_revision_and_original_note_required_and_replacement_has_own_evidence(self):
        original = self.store.remember(**ORIGINAL)
        key = original["task_id"]
        audit = self.store.audit(self.ws)
        for invalid in (dict(title="Proposal", text="Only a guess"), {**FIXED, "source": "   "},
                        {**FIXED, "version": None}, {**FIXED, "text": "password=synthetic"}):
            with self.assertRaises(ValueError):
                self.correct(original, invalid)
        with self.assertRaises(ValueError):
            self.store.correct_note(key, reason=" ", expected_revision=3, **FIXED)
        with self.assertRaises(ValueError):
            self.correct({**original, "revision": True})
        with self.assertRaises(ConflictError):
            self.correct({**original, "revision": 2})
        with self.assertRaises(ConflictError):
            self.correct(original, ORIGINAL)
        self.assertEqual(self.store.audit(self.ws), audit)
        task = self.store.create_task("Normal", "Goal", "Test", self.ws)
        self.store.claim_task(task["id"], self.ws, expected_revision=1)
        self.store.finish_task(task["id"], "Done", self.ws, expected_revision=2,
                               entries=[dict(kind="claim", id="note", text="30 мс")])
        self.store.reopen_task(key, "Уточнить", "Проверить", self.ws, expected_revision=3)
        audit = self.store.audit(self.ws)
        for target, rev in ((key, 4), (task["id"], 3)):
            with self.assertRaises(ConflictError):
                self.store.correct_note(target, expected_revision=rev, reason=REASON, **FIXED)
        self.assertEqual(self.store.audit(self.ws), audit)

    def test_failed_publication_rolls_back_both_tasks_and_the_index(self):
        original = self.store.remember(**ORIGINAL)
        before = self.store.audit(self.ws)
        append = self.store._append

        def interrupted(*args, **kwargs):
            task = append(*args, **kwargs)
            if "superseded_by" in task:
                raise OSError("interrupted before commit")
            return task

        with patch.object(self.store, "_append", side_effect=interrupted), self.assertRaises(OSError):
            self.correct(original)
        reader = ProjectStore(self.project)
        self.assertEqual(reader.audit(self.ws), before)
        card, = reader.recall("ClockTTL")["current"]["matches"]
        self.assertEqual((card["status"], card["revision"], card["claims"][0]["text"]),
                         ("done", 3, ORIGINAL["text"]))
        self.assertTrue(self.correct(original)["created"])

    def test_concurrent_retries_and_different_corrections(self):
        for count in (1, 4):
            old = self.store.remember(**{**ORIGINAL, "title": f"Clock{count}"})
            barrier = Barrier(4)

            def submit(index):
                client = ProjectStore(self.project)
                replacement = {**FIXED, "title": f"Clock{count}", "text": f"Вариант {index % count}"}
                barrier.wait(timeout=15)
                try:
                    return client.correct_note(old["task_id"], expected_revision=3, reason=REASON, **replacement)
                except ConflictError:
                    return None

            before = self.store.audit(self.ws)["events"]
            with ThreadPoolExecutor(max_workers=4) as pool:
                accepted = [item for item in pool.map(submit, range(4)) if item]
            self.assertEqual(len(accepted), 4 if count == 1 else 1)
            self.assertEqual(len({item["task_id"] for item in accepted}), 1)
            self.assertEqual(sum(item["created"] for item in accepted), 1)
            self.assertEqual(self.store.audit(self.ws)["events"], before + 6)

    def test_index_written_by_client_that_only_understands_the_withdrawal(self):
        old = self.store.remember(**ORIGINAL)
        saved = self.correct(old, {**FIXED, "title": "Lifetime", "source": "tests/api"})
        self.store.remember("CurrencyISO", "EUR")
        apply = store._apply

        def legacy_apply(task, ledger, event, conn, **kwargs):
            apply(task, ledger, event, conn, **kwargs)
            if task.pop("superseded_by", None):
                task.pop("related")

        def check_links():
            for key, query in ((old["task_id"], "ClockTTL"), (saved["task_id"], "Lifetime")):
                options = dict(query=query, workspace=self.ws, task_id=key, for_use=True, require_match=True)
                result = self.store.context(**options)
                self.assertEqual(result, self.store.context(**options, full_scan=True))
                cards = {card["task_id"]: card for card in result["matches"]}
                self.assertEqual(cards[old["task_id"]]["superseded_by"], saved["task_id"])
                self.assertEqual(cards[saved["task_id"]]["claims"][0]["action"], "use")

        with patch.object(store, "_apply", legacy_apply):
            self.store.rebuild_index(self.ws)
        check_links()
        with patch.object(self.store, "_packet", wraps=self.store._packet) as read:
            self.store.recall("CurrencyISO", require_match=True)
            read.assert_not_called()
        step = self.store.next_step(self.ws, query="src/clock.py", conditions="linux", version="v1")
        self.assertEqual((step["task"]["superseded_by"], step["warnings"][0]["action"]),
                         (saved["task_id"], "exclude"))
        self.store.rebuild_index(self.ws)
        with patch.object(store, "_apply", legacy_apply):
            self.store.reopen_task(old["task_id"], "Другая проверка", "Сверить", self.ws, expected_revision=6)
        check_links()

    def test_watch_blocks_reuse_of_an_existing_stale_replacement(self):
        path = self.path / "clock.txt"
        path.write_bytes(b"30s")
        binding = self.home / "bindings"
        binding.mkdir(parents=True)
        manifest = {"workspace": self.ws, "sources": [
            dict(source=FIXED["source"], conditions="linux", kind="file", path=path.name)
        ]}
        raw = json.dumps(manifest).encode()
        (binding / (self.project.identity + ".watch.json")).write_bytes(raw)
        settings = dict(schema=1, workspace=self.ws, watch_sha256=sha256(raw).hexdigest())
        (binding / (self.project.identity + ".json")).write_text(json.dumps(settings), encoding="utf-8")
        self.store = ProjectStore(resolve_project(self.path, self.home))
        target = {**FIXED, "sha256_hex": sha256(path.read_bytes()).hexdigest(), "version": None}
        self.store.remember(**target)
        old = self.store.remember(**{**target, "text": ORIGINAL["text"]})
        before = self.store.audit(self.ws)
        append = self.store._append

        def change_during_withdrawal(*args, **kwargs):
            task = append(*args, **kwargs)
            if "superseded_by" in task:
                path.write_bytes(b"changed")
            return task

        with patch.object(self.store, "_append", side_effect=change_during_withdrawal), self.assertRaises(ConflictError):
            self.correct(old, target)
        self.assertEqual(self.store.audit(self.ws), before)
        for text in (FIXED["text"], "Новое утверждение"):
            with self.assertRaises(ConflictError):
                self.correct(old, {**target, "text": text})
        self.assertEqual(self.store.audit(self.ws), before)

    def test_rule_with_live_origin_and_independent_note_on_another_platform(self):
        original = self.store.remember(**ORIGINAL)
        independent = self.store.remember(**{**ORIGINAL, "conditions": "windows"})
        self.store.publish_rule("clock", "TTL в миллисекундах", self.ws, kind="business", scope="API",
                                source=ORIGINAL["source"], conditions="linux", version="trace1", reason="trace",
                                origin_task=original["task_id"], origin_evidence="basis", expected_revision=0,
                                require_origin=True)
        self.correct(original)
        trace = self.store.rule_trace("clock", self.ws, version="v1", conditions="linux")
        self.assertFalse(trace["usable_with_origin"])
        self.assertEqual(trace["steps"][-1]["task_id"], original["task_id"])
        self.assertEqual(trace["steps"][-1]["reasons"], ["observation_withdrawn"])
        result = self.store.recall("ClockTTL", version="v1", conditions="windows", require_origin=True)
        usable = [card["task_id"] for card in result["current"]["matches"]
                  if card["claims"][0]["action"] == "use"]
        self.assertEqual(usable, [independent["task_id"]])
