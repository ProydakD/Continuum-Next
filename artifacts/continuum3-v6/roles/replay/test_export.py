"""Регрессия: сверка не должна менять пары, а в JSONL обязательны оба числа."""
import importlib.util
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path


DIR = Path(__file__).resolve().parent
VERSION_ONE = "--v1" in sys.argv
if VERSION_ONE:
    sys.argv.remove("--v1")
spec = importlib.util.spec_from_file_location("independent", DIR / ("replay-v1.py" if VERSION_ONE else "replay.py"))
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


class ExportRegression(unittest.TestCase):
    def test_roundtrip(self):
        rows = [dict(project="18f19cd427f30d47", metric="I", candidate="TRACE",
                     reference="BASE_I", a=.75, b=.6875, violations=0)]
        initial = [dict(r) for r in rows]
        with tempfile.TemporaryDirectory(dir=DIR) as tmp:
            root = Path(tmp)
            (root / "roster.json").write_bytes(b'{"I":["18f19cd427f30d47"]}\n')
            (root / "rows.jsonl").write_bytes(json.dumps(initial[0]).encode() + b"\n")
            replay.compare_export(root, "I", rows)
            self.assertEqual(rows, initial)
            replay.write_rows(root / "out.jsonl", rows)
            self.assertEqual(json.loads((root / "out.jsonl").read_bytes()), initial[0])

    @unittest.skipIf(VERSION_ONE, "guard added in v2")
    def test_no_partial_output(self):
        with tempfile.TemporaryDirectory(dir=DIR) as tmp:
            out = Path(tmp) / "rows.jsonl"
            for field in ("a", "b"):
                for value in (None, "", True, math.nan, math.inf, "missing"):
                    with self.subTest(field=field, value=value):
                        row = {"a":0, "b":1}
                        if value == "missing":
                            del row[field]
                        else:
                            row[field] = value
                        with self.assertRaises(replay.Disagreement):
                            replay.write_rows(out, [{"a":0, "b":0}, row])
                        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
