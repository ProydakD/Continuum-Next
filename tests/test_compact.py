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

    def test_do_not_expand_short_cards_or_unrelated_schemas(self):
        obj = {"schema": "continuum.context/1", "matches": [{"claims": []}]}
        self.assertEqual(compact_context(obj), obj)
        with self.assertRaises(ValueError):
            expand_context({"schema": "script"})
        with self.assertRaises(ValueError):
            compact_context({"schema": "continuum.handoff/1"})
