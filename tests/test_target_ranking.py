"""Порядок точных адресов до ограничения страницы и выбор следующего шага."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from continuum_next.compact import expand_context
from continuum_next.display import render_context
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


SOURCE = "reports/daily.csv"
TITLE = "DailyReport"
TARGET = dict(version="build7", conditions="night")
STRICT = dict(**TARGET, strict=True, require_origin=True, require_match=True)


class TargetRanking(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        app = root / "app"
        app.mkdir()
        self.store = ProjectStore(resolve_project(app, root / "profile"), actor="reader", strict=True)
        self.ws = self.store.scope

    @staticmethod
    def note(label, env="night"):
        return dict(title=TITLE, text=f"Result {label}", observation=f"Measured {label}",
                    source=SOURCE, conditions=env, project_version="build7", sha256_hex="7" * 64)

    def record(self, *observations, version="build7"):
        key = self.store.create_task(TITLE, "Export", "Review", self.ws, version=version)["id"]
        self.store.claim_task(key, self.ws, expected_revision=1)
        entries = [dict(kind="claim", id="file", text="File ready")]
        for i, observation in enumerate(observations):
            entries.append(dict(kind="evidence", id=f"sample{i}", claim="file", text="Checked count",
                                stance="supports", conditions="night", source=SOURCE, sha256="7" * 64) | observation)
        self.store.checkpoint_task(key, "Measured", "Review", self.ws, expected_revision=2, entries=entries)
        return key

    def pages(self, query, expected, limit=3):
        token = "first"
        cards = []
        while token:
            self.assertLess(len(cards), len(expected))
            page = self.store.recall(query, page=token, limit=limit, include_archive=False, **STRICT)["current"]
            replay = self.store.context(query, self.ws, for_use=True, semantic=True, full_scan=True,
                                        page=token, limit=limit, **STRICT)
            self.assertEqual(page, replay)
            self.assertTrue(page["matches"])
            cards.extend(page["matches"])
            self.assertEqual(page["omitted_tasks"], len(expected) - len(cards))
            token = page["next_page"]
        self.assertCountEqual([row["task_id"] for row in cards], expected)
        return cards

    def step(self, query):
        step = self.store.next_step(self.ws, query=query, **TARGET)
        self.assertEqual(step, self.store.next_step(self.ws, query=query, full_scan=True, **TARGET))
        return step

    def test_exact_target_before_page_cut_and_no_writes(self):
        good = self.store.remember(**self.note("original"))["task_id"]
        later = [self.store.remember(**self.note(i, "day"))["task_id"] for i in range(7)]
        with closing(sqlite3.connect(self.store.path.as_uri() + "?mode=ro", uri=True)) as observer:
            def stamp():
                return observer.execute("PRAGMA data_version").fetchone(), self.store.audit(self.ws)

            before = stamp()
            cards = self.pages(SOURCE, [good, *later], limit=2)
            self.assertEqual(stamp(), before)
        self.assertEqual([row["task_id"] for row in cards], [good, *reversed(later)])
        self.assertEqual([row["claims"][0]["action"] for row in cards], ["use"] + ["recheck"] * len(later))
        self.assertEqual(self.step(SOURCE)["task"]["task_id"], good)

    def test_fully_withdrawn_notes_still_readable_after_current_result(self):
        good = self.store.remember(**self.note("active"))["task_id"]
        withdrawn = []
        for i in range(5):
            row = self.store.remember(**self.note(i))
            self.store.withdraw_note(row["task_id"], reason="Wrong date", expected_revision=row["revision"])
            withdrawn.append(row["task_id"])
        for query in (SOURCE, TITLE):
            with self.subTest(query=query):
                cards = self.pages(query, [good, *withdrawn], limit=5)
                self.assertEqual(cards[0]["task_id"], good)
                self.assertEqual(self.step(query)["decisions"][0]["text"], "Result active")
                for card in cards[1:]:
                    self.assertEqual(card["claims"][0]["action"], "exclude")
                    self.assertNotIn("text", canonical(card["claims"]))
        old = self.store.context(workspace=self.ws, task_id=withdrawn[0], for_use=True, **STRICT)["matches"][0]
        self.assertEqual(old["task_id"], withdrawn[0])
        self.assertNotIn("text", canonical(old["claims"]))

    def test_observation_pair_cannot_come_from_another_source_or_measurement(self):
        good = self.record(dict(project_version="build7", version="meter3"), version="build6")
        adjacent = self.record(dict(conditions="day"), dict(source="reports/monthly.csv"))
        split = self.record(dict(project_version="build6"), dict(conditions="day"))
        cards = self.pages(SOURCE, [good, adjacent, split], limit=1)
        self.assertEqual(cards[0]["task_id"], good)
        self.assertEqual([row["claims"][0]["action"] for row in cards], ["use", "recheck", "recheck"])
        self.assertEqual(self.step(SOURCE)["task"]["task_id"], good)

    def test_literal_title_and_normalized_target_are_consistent(self):
        title = "Выгрузка за сутки"
        good = self.store.remember(**(self.note("active") | dict(title=title)))["task_id"]
        self.store.remember(**(self.note("later", "day") | dict(title=title)))
        args = STRICT | dict(conditions=" night ", for_use=True, limit=1, semantic=True)
        indexed = self.store.context(title, self.ws, **args)
        self.assertEqual(indexed, self.store.context(title, self.ws, full_scan=True, **args))
        self.assertEqual(indexed["matches"][0]["task_id"], good)
        self.assertEqual(self.step(title)["task"]["task_id"], good)

    def test_shared_prerequisite_does_not_authorize_another_method(self):
        key = self.store.create_task(TITLE, "Export", "Review", self.ws, version="build7")["id"]
        self.store.claim_task(key, self.ws, expected_revision=1)
        entries = []
        for claim, method, requires in (("ready", "Setup", []), ("export", "Daily.send()", ["ready"]),
                                        ("retry", "Daily.send$()", ["ready"]), ("sync", "Daily.send_()", ["export"])):
            entries.append(dict(kind="claim", id=claim, text=method, requires=requires))
            entries.append(dict(kind="evidence", id="check_" + claim, claim=claim, text=method, stance="supports",
                                source=SOURCE, conditions="night", sha256="7" * 64))
        self.store.checkpoint_task(key, "Measured", "Review", self.ws, expected_revision=2, entries=entries)
        for query, expected in (("Daily.send()", ["ready", "export"]), ("Daily.send$()", ["ready", "retry"]),
                                ("Daily.send_()", ["ready", "export", "sync"])):
            with self.subTest(query=query):
                card, = self.pages(query, [key])
                self.assertEqual([row["id"] for row in card["claims"] if row["action"] == "use"], expected)
                self.assertEqual([row["claim"] for row in self.step(query)["decisions"]], expected)

    def test_fresh_counterexample_and_independent_positive_are_visible_together(self):
        keys = [self.store.remember(**self.note(i))["task_id"] for i in range(6)]
        conflict = self.record({}, dict(stance="contradicts"))
        for i in range(6):
            keys.append(self.store.remember(**self.note(f"day {i}", "day"))["task_id"])
        cards = self.pages(SOURCE, [*keys, conflict], limit=2)
        self.assertEqual(cards[0]["task_id"], conflict)
        self.assertIn("contested", cards[0]["claims"][0]["reasons"])
        self.assertEqual(cards[1]["claims"][0]["action"], "use")
        step = self.step(SOURCE)
        self.assertFalse(step["decisions"])
        self.assertIn("contested", step["warnings"][0]["reasons"])

    def test_previous_order_and_changed_target_require_restart(self):
        self.store.remember(**self.note("one"))
        self.store.remember(**self.note("two", "day"))

        def old_order(value):
            if isinstance(value, list) and value and str(value[0]).startswith("search-page/"):
                return canonical(["search-page/1", *value[1:]])
            return canonical(value)

        def read(token, **changes):
            return self.store.recall(SOURCE, page=token, limit=1, include_archive=False, **(STRICT | changes))

        token = read("first")["current"]["next_page"]
        with self.assertRaisesRegex(ValueError, "restart"):
            read(token, conditions="day")
        with patch("continuum_next.context.canonical", side_effect=old_order):
            old = read("first")["current"]["next_page"]
        with self.assertRaisesRegex(ValueError, "restart"):
            read(old)

    def test_method_search_rejects_pages_and_deltas_from_before_standalone_counters(self):
        query = "DailyReport.send()"
        for result in ("original", "repeat"):
            self.record(dict(text=f"{query} {result}"))

        # Эмулируем только прежнюю привязку на неизменном журнале и с тем же читателем.
        def previous_binding(value):
            if isinstance(value, list) and value and isinstance(value[0], str):
                if value[0].startswith("search-page/"):
                    return canonical(["search-page/3.4", *value[1:]])
                if value[0].startswith("step-search/"):
                    return canonical(["step-search/2.4", *value[1:]])
            return canonical(value)

        options = dict(query=query, mode="context", limit=1, **TARGET)
        with patch("continuum_next.context.canonical", previous_binding):
            page = self.store.retrieve(self.ws, **options)["next_page"]
        with patch("continuum_next.next_step.canonical", previous_binding):
            delta = self.store.next_step(self.ws, query=query, **TARGET)["cursor"]
        self.assertTrue(page)
        self.assertTrue(delta)
        with self.subTest(cursor="page"), self.assertRaisesRegex(ValueError, "restart"):
            self.store.retrieve(self.ws, page=page, **options)
        with self.subTest(cursor="delta"), self.assertRaisesRegex(ValueError, "restart"):
            self.store.next_step(self.ws, query=query, cursor=delta, **TARGET)

    def test_large_counterexample_survives_group_omission_before_a_positive(self):
        good = self.store.remember(**self.note("active"))["task_id"]
        conflict = self.store.create_task(TITLE, "Export", "Review", self.ws, version="build7")["id"]
        self.store.claim_task(conflict, self.ws, expected_revision=1)
        entries = [dict(kind="claim", id="file", text="Disputed result")]
        for i in range(60):
            entries.append(dict(kind="evidence", id=f"sample{i}", claim="file", text="Private observation",
                                stance="contradicts" if i == 59 else "supports", conditions="night",
                                source=SOURCE, version=f"probe{i}", sha256="7" * 64))
        for offset in range(0, len(entries), 10):
            self.store.checkpoint_task(conflict, "Measured", "Review", self.ws, expected_revision=2 + offset // 10,
                                       release=False, entries=entries[offset:offset + 10])
        before = self.store.audit(self.ws)
        for query in (SOURCE, TITLE):
            recall = self.store.recall(query, page="first", include_archive=False, **STRICT)["current"]
            small = self.store.context(query, self.ws, max_bytes=2048, for_use=True, semantic=True,
                                       fit_compact=True, evidence_mode="refs", page="first", **STRICT)
            self.assertLessEqual(len(canonical(small).encode()), 2048)
            for page in (recall, expand_context(small)):
                with self.subTest(query=query, schema=page["schema"]):
                    card = page["matches"][0]
                    self.assertEqual(card["task_id"], conflict)
                    self.assertEqual(card["claims"], [])
                    self.assertEqual(card["omitted_claims"], 1)
                    self.assertIn("contested", render_context(page))
                    self.assertIn("contested", card["omitted_reasons"])
                    self.assertNotIn("Disputed result", canonical(page))
                    self.assertNotIn("Private observation", canonical(page))
            self.assertEqual(recall["matches"][1]["task_id"], good)
            self.assertEqual(recall["matches"][1]["claims"][0]["action"], "use")
            detailed = self.store.context(query, self.ws, max_bytes=65536, for_use=True, semantic=True,
                                          page="first", **STRICT)["matches"][0]
            self.assertIn("contested", detailed["claims"][0]["reasons"])
            self.assertNotIn("omitted_reasons", detailed)
        self.assertEqual(self.store.audit(self.ws), before)

    def test_omitted_reasons_fit_even_when_a_group_nearly_fills_the_card(self):
        key = self.record({}, dict(stance="contradicts"))
        self.store.claim_task(key, self.ws, expected_revision=3)
        entries = [dict(kind="claim", id=f"pending{i}", text="Private plan") for i in range(10)]
        self.store.checkpoint_task(key, "Measured", "Review", self.ws, expected_revision=4, entries=entries)
        for size in range(2048, 4608, 61):
            page = self.store.context(workspace=self.ws, task_id=key, for_use=True, max_bytes=size, **STRICT)
            self.assertLessEqual(len(canonical(page).encode()), size)
            card, = page["matches"]
            self.assertIn("contested", canonical(card))
            self.assertNotIn("Private plan", canonical(card))
            if card["omitted_claims"]:
                self.assertTrue(card["omitted_reasons"])
            else:
                self.assertNotIn("omitted_reasons", card)
                self.assertFalse(card["truncated"])
