import json
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store
from continuum_next.compact import compact_context, expand_context
from continuum_next.demo import export_scenario
from continuum_next.ledger import canonical


class TableContext(unittest.TestCase):
    def test_roundtrip_keeps_dependencies_attempts_and_links(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "demo.db"
            first = export_scenario(path)["task"]["id"]
            store = Store(path)
            task = store.create_task("Дублирование", "Проверка", "Первый шаг", version="v1",
                                     related=[first])["id"]
            store.claim_task(task, expected_revision=1)
            plan = json.loads((examples / "plan.json").read_bytes())
            attempt = json.loads((examples / "plan-observation.json").read_bytes())
            store.checkpoint_task(task, "Далее", "Результат", expected_revision=2, entries=plan + attempt + [
                {"kind": "withdraw", "target": "writer", "reason": "Проверен другой файл"}])
            for size in (2048, 24576):
                full = store.context(task_id=task, since=2, max_bytes=size)
                before = canonical(full)
                packed = compact_context(full)
                self.assertEqual(expand_context(json.loads(canonical(packed))), full)
                self.assertLessEqual(len(canonical(packed).encode()), len(before.encode()))
                self.assertEqual(canonical(full), before)
            self.assertEqual(packed["schema"], "continuum.context-table/1")

    def test_fit_adds_whole_groups_without_exposing_hidden_text(self):
        with tempfile.TemporaryDirectory() as work:
            store = Store(Path(work) / "study.db")
            task = store.create_task("Проверка", "Цепочка", "Шаг")["id"]
            store.claim_task(task, expected_revision=1)
            entries = [{"kind": "claim", "id": f"c{i}", "text": "Hidden proposal",
                        "requires": [f"c{i-1}"] if i else []} for i in range(48)]
            store.checkpoint_task(task, "Далее", "Результат", expected_revision=2, entries=entries)
            for budget in (2048, 4096, 8192):
                args = dict(task_id=task, for_use=True, max_bytes=budget)
                base = store.context(**args)
                fit = store.context(**args, fit_compact=True)
                self.assertEqual(fit, store.context(**args, fit_compact=True, full_scan=True))
                self.assertNotIn("Hidden proposal", canonical(fit))
                self.assertLessEqual(len(canonical(fit).encode()), budget)
                before = base["matches"][0]["claims"]
                after = expand_context(fit)["matches"][0]["claims"]
                self.assertEqual(before, after[:len(before)])
                self.assertGreater(len(after), len(before))
                self.assertEqual([row["id"] for row in after], [f"c{i}" for i in range(len(after))])
                self.assertTrue(all(row["action"] == "recheck" for row in after))

    def test_fit_keeps_metadata_when_the_same_claims_already_fit(self):
        with tempfile.TemporaryDirectory() as work:
            store = Store(Path(work) / "study.db")
            store.create_task("Quartz", "x", "N" * 380)
            task = store.create_task("Quartz", "x", "y")["id"]
            store.claim_task(task, expected_revision=1)
            entries = [{"kind": "claim", "id": f"key{i}", "text": "short"} for i in range(10)]
            store.checkpoint_task(task, "next", "done", expected_revision=2, entries=entries)
            full = store.context("Quartz")
            self.assertLessEqual(len(canonical(compact_context(full)).encode()), 2148)
            for budget in (2048, 2148, 2222, 2300, 2650, 4000):
                with self.subTest(budget=budget):
                    fit = store.context("Quartz", max_bytes=budget, fit_compact=True)
                    self.assertLessEqual(len(canonical(fit).encode()), budget)
                    self.assertEqual(expand_context(fit), full)

    def test_do_not_expand_short_cards_or_unrelated_schemas(self):
        obj = {"schema": "continuum.context/1", "matches": [{"claims": []}]}
        self.assertEqual(compact_context(obj), obj)
        with self.assertRaises(ValueError):
            expand_context({"schema": "script"})
        with self.assertRaises(ValueError):
            compact_context({"schema": "continuum.handoff/1"})
