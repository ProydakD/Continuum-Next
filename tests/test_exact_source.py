import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_next import search_index
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


SOURCE = "catalog/налоги/resolveTax.py"


class ExactSourceTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        project = root / "example"
        project.mkdir()
        (project / "package.json").write_bytes(b"{}")
        self.store = ProjectStore(resolve_project(project, root / "profile"), actor="reader", strict=True)
        self.ws = self.store.project.workspace

    def note(self, source, version="v2", title="Замер"):
        return self.store.remember(title, "Answer:" + version, observation="Proof:" + version,
                                   source=source, version="unit-1", conditions="unit",
                                   project_version=version)["task_id"]

    def both(self, query=SOURCE, *, store=None, version="v2", **options):
        reader = store or self.store
        args = dict(query=query, workspace=self.ws, version=version, conditions="unit", for_use=True, **options)
        result = reader.context(**args)
        self.assertEqual(result, reader.context(full_scan=True, **args))
        return result

    def test_exact_source_precedes_cutoff_without_reading_all_same_basenames(self):
        target = self.note(SOURCE, "v1")
        for i in range(24):
            self.note(f"elsewhere{i}/resolveTax.py")
        for limit in (1, 5):
            with (patch.object(search_index, "_snapshot", wraps=search_index._snapshot) as snapshots,
                  patch.object(self.store, "_read", side_effect=AssertionError("unexpected replay"))):
                result = self.store.recall(SOURCE, version="v2", conditions="unit", limit=limit,
                                           include_archive=False)["current"]
            self.assertEqual(snapshots.call_count, limit)
            self.assertEqual(result["omitted_tasks"], 25 - limit)
            card = result["matches"][0]
            self.assertEqual(card["task_id"], target)
            row, = card["claims"]
            self.assertEqual((row["action"], row["usable"]), ("recheck", False))
            self.assertNotIn("Answer:v1", canonical(result))
            self.assertNotIn("Proof:v1", canonical(result))
            self.assertEqual(row["evidence"][0]["source"], SOURCE)
        current = self.store.recall(SOURCE, version="v1", conditions="unit", include_archive=False)["current"]
        self.assertEqual(current["matches"][0]["task_id"], target)
        row, = current["matches"][0]["claims"]
        self.assertEqual((row["action"], row["text"]), ("use", "Answer:v1"))

    def test_basename_prefers_the_requested_version_without_authorizing_a_path(self):
        first = self.note("inbox/readPrice.py", "v2")
        second = self.note("outbox/readPrice.py", "v1")
        for version, expected in (("v2", first), ("v1", second)):
            with self.subTest(version=version):
                result = self.both("readPrice.py", version=version, require_match=True, limit=1, explain=True)
                card, = result["matches"]
                self.assertEqual(card["task_id"], expected)
                self.assertEqual(card["explanation"]["reason"], "no_matching_observation")
                self.assertEqual(card["claims"][0]["action"], "recheck")
                self.assertNotIn("Answer:", canonical(result))

    def test_reverse_order_missing_and_rebuilt_index_and_literal_paths(self):
        other = self.note("other/resolveTax.py")
        target = self.note(SOURCE, "v1")
        for variant in (SOURCE.lower(), "./" + SOURCE, SOURCE.replace("/", "\\"), "resolveTax.py", "py"):
            self.assertEqual(self.both(variant, limit=1)["matches"][0]["task_id"], other)
        windows = self.note(r"..\lib\resolveTax.py", "v1")
        with self.store._tx(write=True) as db:
            db.execute("DELETE FROM search_terms")
        for rebuilt in (False, True):
            if rebuilt:
                self.store.rebuild_index(self.ws)
            self.assertEqual(self.store.audit(self.ws, diagnostics=True)["index_ready"], rebuilt)
            for path, key in ((SOURCE, target), (r"..\lib\resolveTax.py", windows)):
                for semantic in (False, True):
                    result = self.both(path, limit=1, semantic=semantic, max_bytes=2048)
                    self.assertEqual(result["matches"][0]["task_id"], key)
                    self.assertEqual(result["matches"][0]["claims"][0]["action"], "recheck")

    def test_version_then_recency_across_pages_focus_and_links(self):
        current = self.note(SOURCE)
        newer = self.note(SOURCE, title="Повтор")
        old = self.note(SOURCE, "v1")
        other = self.note("extra/resolveTax.py")
        for version, expected in (("v2", [newer, current, old, other]), ("v1", [old, newer, current, other])):
            token, seen = "first", []
            while token:
                page = self.both(version=version, since=1, page=token, semantic=True,
                                 max_bytes=2048 if not seen else 5000, limit=1 if not seen else 2)
                for card in page["matches"]:
                    self.assertEqual(card["changes"]["after_seq"], 1)
                    seen.append(card["task_id"])
                self.assertEqual(seen, expected[:len(seen)])
                self.assertEqual(page["omitted_tasks"], 4 - len(seen))
                token = page["next_page"]
            self.assertEqual(seen, expected)
        focus = self.store.create_task("Фокус", "Цель", "Шаг", self.ws, related=[other])["id"]
        cards = self.both(task_id=focus, limit=3)["matches"]
        self.assertEqual([card["task_id"] for card in cards], [focus, other, newer])
        self.assertEqual([card["relation"] for card in cards], ["focus", "linked", "search"])
        self.assertEqual(self.both(task_id=old, limit=1)["matches"][0]["task_id"], old)

    def test_attempt_alone_is_not_an_exact_evidence_source(self):
        target = self.note(SOURCE, "v1")
        task = self.store.create_task("Опыт", "Проверка", "Шаг", self.ws, version="v2")["id"]
        self.store.claim_task(task, self.ws, expected_revision=1)
        self.store.checkpoint_task(task, "Шаг", "Итог", self.ws, expected_revision=2, entries=[
            dict(kind="claim", id="a", text="Гипотеза"),
            dict(kind="attempt", id="try", hypotheses=["a"], text="Замер", status="failed", source=SOURCE,
                 version="v2", conditions="unit", seconds=1, cost=0, result="Сбой", retry_when="Завтра")])
        self.assertEqual([card["task_id"] for card in self.both()["matches"]], [target, task])

    def test_path_hints_occupy_only_spare_slots_and_preserve_every_page(self):
        windows = SOURCE.replace("/", "\\")
        alternate = self.note(windows)
        neighbors = [self.note(f"west{n}/resolveTax.py", "v2" if n % 2 else "v1") for n in range(7)]
        literal = self.note(SOURCE, "v1")
        for requested, direct, second in ((SOURCE, literal, alternate), (windows, alternate, neighbors[-2])):
            with self.subTest(path=requested):
                page = self.both(requested, limit=2, semantic=True, page="first")
                self.assertEqual([row["task_id"] for row in page["matches"]], [direct, second])
                ids = []
                while True:
                    for card in page["matches"]:
                        self.assertNotIn(card["task_id"], ids)
                        ids.append(card["task_id"])
                        if card["task_id"] in neighbors:
                            self.assertEqual(card["claims"][0]["action"], "recheck")
                    if not page["next_page"]:
                        break
                    page = self.both(requested, limit=3, semantic=True, page=page["next_page"])
                self.assertCountEqual(ids, [literal, alternate, *neighbors])

    def test_scoped_review_changes_action_not_rank(self):
        target = self.note(SOURCE, "v1")
        self.note("elsewhere/resolveTax.py")
        scoped = ProjectStore(self.store.project, strict=True, review_scope="release:stable:" + "a" * 64)
        change = dict(workspace=self.ws, source=SOURCE, conditions="unit", version="unit-2", reason="Смена")
        scoped.impact(**change, confirm=scoped.impact(**change)["digest"])
        scoped.rebuild_index(self.ws)
        for reader, action in ((self.store, "use"), (scoped, "recheck")):
            for version in ("v1", "v2"):
                card, = self.both(store=reader, limit=1, version=version)["matches"]
                self.assertEqual(card["task_id"], target)
                self.assertEqual(card["claims"][0]["action"], action if version == "v1" else "recheck")

    def test_retired_rule_only_by_focus(self):
        rule = self.store.publish_rule("tax", "Тариф", self.ws, kind="architecture", source=SOURCE,
                                       scope="client", reason="Замер", conditions="unit", version="a",
                                       project_version="v2", expected_revision=0)
        self.store.retire_rule("tax", "Архив", self.ws, expected_revision=1)
        self.assertFalse(self.both()["matches"])
        card, = self.both(task_id=rule["id"])["matches"]
        self.assertTrue(card["rule"]["retired"])
        self.assertNotIn("text", card["rule"])
        self.assertEqual(card["claims"][0]["action"], "exclude")
