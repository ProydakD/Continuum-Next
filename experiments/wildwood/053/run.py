"""Два запуска за одинаковый бюджет: повтор или вычитание чужих наблюдений."""
from collections import Counter
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from continuum_next import planning
sys.path.insert(0, str(Path("tests").resolve()))
import test_273_pairs as pairs


OLD = "b0741a9e134ab46352cd19805a2048eb46646940"


def historical(directory):
    path = Path(directory) / "old.py"
    path.write_bytes(subprocess.check_output(["git", "show", OLD + ":continuum_next/planning_history.py"]))
    spec = spec_from_file_location("continuum_next.historical", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def changed_packet(original):
    def subtract(task, plans, entries, **kwargs):
        kept = [entry for entry in entries if entry["id"] not in ("stage", "old")]
        return original(task, plans, kept, **kwargs)
    return subtract


def diagnose(history):
    results = Counter(tests=0, wrong=0, missed=0, false_alarm=0, repeat_alarm=0)
    now = pairs.current()
    with patch.object(planning, "planning_history", history):
        for stance, left, method, name, hypotheses, right in product(
            ("supports", "contradicts"), "ab", (None, "main", "other"),
            ("rotated", "new"), ("ba", "abc"), "ab"
        ):
            samples = (pairs.Sample("hunter", "main", "rotated", "ab", left),
                       pairs.Sample("echo", method, name, hypotheses, right))
            expected, actual = pairs.compare(now, samples, stance)
            _, again = pairs.compare(now, samples, stance)
            with patch.object(pairs, "packet", changed_packet(pairs.packet)):
                _, shadow = pairs.compare(now, samples, stance)
            # Решение и агрегированные голоса, не нестабильные объяснения.
            wrong = expected[1:] != actual[1:]
            alarm = shadow[1:] != actual[1:]
            results.update(dict(tests=1, wrong=wrong, missed=wrong and not alarm,
                                false_alarm=alarm and not wrong, repeat_alarm=again[1:] != actual[1:]))
    return results


with TemporaryDirectory() as work:
    print(json.dumps(dict(old=diagnose(historical(work)), current=diagnose(planning.planning_history))))
