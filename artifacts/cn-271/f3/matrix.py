"""Проверка по прямому попарному определению без индексов реализации.

Запускать из корня проверяемого снимка: python -I -B -X utf8 PATH/matrix.py
"""
from hashlib import sha256
from itertools import combinations, product
import json
from pathlib import Path
import sys

repo = Path.cwd()
sys.path[:0] = [str(repo), str(repo / "tests")]
import continuum_next
from test_270_planning import choose, measurement, packet, plan, policy

slots = range(3)
labels = ("XXX", "XXY", "XYX", "YXX", "XYZ")  # Все 5 разбиений трёх подписей.
keys = ["read-a", "read-b", "read-c"]
report = dict(version=continuum_next.__version__, python=sys.version.split()[0], files={
    path: sha256((repo / path).read_bytes()).hexdigest() for path in [
        "continuum_next/planning.py", "continuum_next/planning_history.py", "tests/test_270_planning.py"]
})


def matches(i, j, methods, texts):
    if methods[i] is not None and methods[j] is not None:
        return methods[i] == methods[j]
    return texts[i] == texts[j]


def check(kind, expected, actual, inputs):
    results = report.setdefault(kind, dict(cases=0, mismatches=0))
    results["cases"] += 1
    if actual != expected:
        results["mismatches"] += 1
        results.setdefault("first_difference", dict(inputs=inputs, expected=expected, actual=actual))


def verify(texts, methods, mapping):
    designs = [plan(h, text=texts[i]) for i, h in enumerate("abc")]
    for states in product(("absent", "failed", "retry"), repeat=3):
        failures = [measurement("abc"[i], str(i), status="failed") for i in slots if states[i] != "absent"]
        retries = ["try-" + str(i) for i in slots if states[i] == "retry"]
        result = choose(packet("now", *failures, designs=designs), policy=mapping, compare_history=True,
                        retry_failed=retries or None)
        expected = [keys[i] for i in slots if any(
            states[j] == "failed" and matches(i, j, methods, texts) for j in slots)]
        check("repeats", expected, result["history_effect"]["skipped_as_repeat"], [texts, methods, states])
    for excluded in product("ab", repeat=3):
        # Свой источник на каждую попытку. Меняются только исключения отрицательных исходов.
        events = []
        for i in slots:
            designs[i]["outcomes"] = plan(excluded[i])["outcomes"]
            event = measurement(excluded[i], str(i), hit=False)
            event[-1]["experiment"] = keys[i]
            events.append(event)
        result = choose(packet("now", *events, designs=designs), policy=mapping)
        disputed = set()
        for i, j in combinations(slots, 2):
            if matches(i, j, methods, texts) and excluded[i] != excluded[j]:
                disputed.update((i, j))
        actual = [i for i, row in enumerate(result["attempts"]) if "conflicting_observations" in row["reasons"]]
        check("conflicts", sorted(disputed), actual, [texts, methods, excluded])


for methods in product((None, "u", "v", "w"), repeat=3):
    mapping = policy()
    mapping["bindings"] = [dict(row, method=method)
                           for row, method in zip(mapping["bindings"], methods) if method is not None]
    for texts in labels:
        verify(texts, methods, mapping)

print(json.dumps(report, indent=2))
sys.exit(int(any(report[key]["mismatches"] for key in ("repeats", "conflicts"))))
