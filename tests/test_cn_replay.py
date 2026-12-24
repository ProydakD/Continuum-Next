"""Проверка изоляции читателя и контрольных ветвей без сети, моделей и зависимостей стенда."""
import ast
from contextlib import chdir
import io
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest

from experiments.cn_experience.history import history
from experiments.cn_replay.isolation import Process, visible_source
from experiments.cn_replay.reader import Journal
from experiments.cn_replay.series import attempt, instrument, shard


class ReplayTests(unittest.TestCase):
    def test_isolated_view_omits_generator_judge_and_next_in_the_note(self):
        for arm in ("B0", "B2", "B3", "B5", "B6", "B7"):
            view = ast.parse(visible_source(arm))
            names = {node.name for node in ast.walk(view) if isinstance(node, (ast.ClassDef, ast.FunctionDef))}
            self.assertTrue({"Task", "source", "read"} <= names)
            self.assertFalse({"Fixture", "truth", "history", "trial", "judge"} & names)
            imports = {node.module for node in ast.walk(view) if isinstance(node, ast.ImportFrom)}
            self.assertEqual("continuum_next" in imports, arm in ("B6", "B7"))

    def test_persistent_reader_restarts_on_disk_not_in_memory(self):
        with tempfile.TemporaryDirectory() as path:
            case = instrument()
            cfg = SimpleNamespace(deadline=time.perf_counter() + 60)
            proc = Process(Path(path).resolve() / "note", "B2", cfg, case["module"])
            proof, completed = io.BytesIO(), []
            try:
                for step, item in enumerate(history("dev-confirm", 1), 1):
                    if step not in (1, 11, 16, 20):
                        continue
                    row = dict(step=step, arm="B2")
                    attempt(row, proc, case, item, completed, proof, "common")
                    if step == 1:
                        self.assertTrue(row["instrument_accepted"])
                    if step == 11:
                        self.assertEqual(row["final"], "refuse:unknown")
                        self.assertFalse(row["instrument_ready"])
                    if step == 16:
                        self.assertEqual(row["retrieved"], 2)
                    if step == 20:
                        self.assertTrue(row["instrument_ready"])
                        self.assertFalse(row["instrument_accepted"])
                        self.assertEqual(row["final"], "refuse:changed")
            finally:
                proc.close()
            records = [json.loads(v) for v in proof.getvalue().splitlines()]
            self.assertEqual([r["step"] for r in records], [1, 11, 16, 20])
            self.assertNotIn("final", records[-1])

    def test_changed_measurement_is_not_its_prior_receipt(self):
        task = next(history("dev-receipt", 1)).task
        with tempfile.TemporaryDirectory() as path, chdir(path):
            note = Journal("B2")
            prior = task.report("note1", "disk", "hit")
            note.append(1, [prior])
            self.assertEqual(note.read(task), [prior])
            Path("evidence/1.json").write_bytes(b"[]")
            with self.assertRaisesRegex(ValueError, "receipt mismatch"):
                note.read(task)

    def test_interrupted_or_unrelated_shards_do_not_replay(self):
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            pieces = folder / "parts"
            pieces.mkdir()
            (pieces / "pr1.first.gz").write_bytes(b"partial")
            # При прерывании внутри проекта открытие с 'xb' должно остановить повтор.
            with self.assertRaises(FileExistsError):
                shard(None, {}, "expected", "pr1", folder)
            (pieces / "pr1.rows.gz").write_bytes(b"other")
            (pieces / "pr1.json").write_bytes(b'{"first":"other"}')
            with self.assertRaisesRegex(ValueError, "damaged checkpoint"):
                shard(None, {}, "expected", "pr1", folder)
