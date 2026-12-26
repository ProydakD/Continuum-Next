"""Временные двоичные пробы чувствительности теста, без изменения файлов тестов."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path("tests").resolve()))
import test_274_cursor as cursor
from continuum_next import planning_report
from continuum_next.receipts import _junit

OFFSET = "test_bad_cursor_and_boundaries"
SIZE = "test_utf8_single_row_budget"
choose = cursor.choose


def thinner_offset(self):
    with self.assertRaisesRegex(ValueError, "offset must be an integer"):
        cursor.choose(cursor.packet(), offset=-1)


def thinner_size(self):
    with self.assertRaisesRegex(ValueError, "one planning row exceeds"):
        value = {g: [] for g in cursor.GROUPS[:7]}
        value.update(hypothesis_states={}, ranked=[{"id": "x" * 25000}])
        cursor.explain(value, [], 0, "a" * 64)


def probe(path, variant, fault):
    def offset(*args, **kwargs):
        v = kwargs.get("offset")
        if (fault == "practice" and v == -1) or (fault == "held" and v is True):
            return {}
        return choose(*args, **kwargs)

    def test(name, short):
        full = getattr(cursor.CursorContract, name)
        return {"original": full, "wrapper": lambda self: full(self),
                "empty": lambda self: None, "thin": short}[variant]

    suite = type("Future", (cursor.CursorContract,), {
        OFFSET: test(OFFSET, thinner_offset), SIZE: test(SIZE, thinner_size)})
    limit = {"clean": 24576, "practice": 26000, "held": 24577}[fault]
    cases = []
    with patch.object(cursor, "choose", offset), patch.object(planning_report, "_LIMIT", limit):
        for name in (OFFSET, SIZE):
            outcome = suite(name).run()
            assert not outcome.errors, outcome.errors
            tag = "" if outcome.wasSuccessful() else "<failure/>"
            cases.append(f'<testcase name="{name}">{tag}</testcase>')
    path.write_text("<testsuite>" + "".join(cases) + "</testsuite>", encoding="utf-8")
    return _junit(path, suite_digest=True)


with TemporaryDirectory() as work:
    results = {}
    for variant in ("original", "wrapper", "empty", "thin"):
        receipts = [probe(Path(work) / "probe.xml", variant, fault)
                    for fault in ("clean", "practice", "held")]
        clean, practice, held = receipts
        if not results:
            reference = clean
        green = clean == reference
        assert all(r["suite_sha256"] == reference["suite_sha256"] for r in receipts)
        results[variant] = dict(green=green, paired_accept=green and practice["counts"]["failures"] == 2,
                                fails=[r["counts"]["failures"] for r in receipts],
                                held_both=held["counts"]["failures"] == 2)
    print(json.dumps(results))
