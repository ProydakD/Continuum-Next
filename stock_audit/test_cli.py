"""Проверки процесса чтения, ошибок и выходного формата сверх первичной приёмки."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
EVENTS = "warehouse,event_id,sku,occurred_at,delta\n"
COUNTS = "warehouse,sku,revision,counted\n"
AT = "2026-12-01T10:00:00Z"


class Command(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.events = Path(work.name) / "движения.csv"
        self.counts = Path(work.name) / "склад.csv"
        self.events.write_text(EVENTS + "Тула,E1,Яблоко," + AT + ",1\n", encoding="utf-8-sig")
        self.counts.write_text(COUNTS + "Тула,Яблоко,1,1\n", encoding="utf-8")

    def cli(self, expected, *args, at=AT):
        result = subprocess.run(
            [sys.executable, "-B", "-S", str(ROOT / "stock_audit.py"), str(self.events), str(self.counts),
             "--as-of", at, *args], capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected == 2:
            self.assertEqual(result.stdout, "")
            self.assertIn("Ошибка сверки", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        else:
            self.assertEqual(result.stderr, "")
        return result.stdout

    def test_match_and_bom(self):
        report = json.loads(self.cli(0, "--only-differences"))
        self.assertEqual(report["rows"], [])
        self.assertEqual(report["summary"], {"ok": 1})
        self.assertIn("Тула,Яблоко,1,1,0,ok", self.cli(0, "--format", "csv"))

    def test_sample(self):
        self.events, self.counts = ROOT / "samples/events.csv", ROOT / "samples/counts.csv"
        report = json.loads(self.cli(1))
        self.assertEqual(report["summary"], {"ok": 2, "shortage": 1, "unexpected": 1, "uncounted": 1})
        csv = self.cli(1, "--format", "csv", "--only-differences")
        self.assertEqual(csv.splitlines()[1:], ["East,BAG,3,,,uncounted", "East,BOOK,8,7,-1,shortage",
                                               "East,MAP,,1,,unexpected"])

    def test_invalid_instants(self):
        for invalid in ("2026-12-01T10:00:00", "2026-12-01T13:00:00+02:65", "2026-02-29T12:00:00Z"):
            with self.subTest(at=invalid):
                self.cli(2, at=invalid)

    def test_invalid_readings_never_return_partial_report(self):
        first = "Тула,Яблоко,1,1\n"
        for row in ("Тула,Яблоко,1,2", "Тула,Яблоко,0,2", "Тула,Яблоко,1,-1", 'Тула,"Яблоко,1,2',
                    "Тула,Яблоко,1,1,extra", "Тула,Яблоко,1,NaN", "Тула,Яблоко,1", "Тула,,1,1"):
            self.counts.write_text(COUNTS + first + row + "\n", encoding="utf-8")
            with self.subTest(row=row):
                self.cli(2)

    def test_missing_or_unreadable_input(self):
        self.counts.write_bytes(b"\xff")
        self.cli(2)
        self.counts = self.counts.with_name("absent.csv")
        self.cli(2)
