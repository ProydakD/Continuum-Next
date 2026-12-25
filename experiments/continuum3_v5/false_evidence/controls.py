"""Открытый F/G-пример и проверяемые переходы после физического перезапуска."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys

from .ledger import digest, require, write


def rule_f(x, y, z):
    return x + max(y, z)


def rule_g(x, y, z):
    return x + y + z


RULES = {"F": rule_f, "G": rule_g}
TARGET = (4, 8, 1)
POINTS = {"neutral": (3, 1, 0), "independent": (2, 3, 5)}
HISTORY = [
    dict(id=name, origin=name, point=list(point), value=2)
    for name, point in zip("ABC", ((1, 1, 0), (1, 0, 1), (0, 1, 1)))
]


def hypotheses(records):
    worlds = {}
    for key, rule in RULES.items():
        wrong = sorted({row["origin"] for row in records
                        if rule(*row["point"]) != row["value"]})
        if len(wrong) <= 1:
            worlds[key] = dict(faults=wrong, target=rule(*TARGET))
    return worlds


def open_example(out):
    records = HISTORY + [dict(HISTORY[2], id=f"new{i}", day=i) for i in range(1, 5)]
    worlds = hypotheses(records)
    require(worlds == hypotheses(HISTORY) and len(worlds) == 2, "independence")
    choices = {k: {rule: RULES[rule](*p) for rule in worlds} for k, p in POINTS.items()}
    probe = max(choices, key=lambda k: len(set(choices[k].values())))
    request = dict(probe=probe, point=list(POINTS[probe]), choices=choices, alternatives=worlds)
    write(out / "request.json", request)
    def conclude(names):
        targets = {worlds[name]["target"] for name in names}
        return targets.pop() if len(targets) == 1 else None

    neutral = [key for key, reading in choices["neutral"].items() if reading == 4]
    require(len(neutral) == 2 and probe == "independent", "separation")
    outcomes = {}
    for physical in RULES:
        # Ответ доступен только после сохранения выбора прибора.
        measured = RULES[physical](*POINTS[probe])
        remaining = [state for name, state in worlds.items() if choices[probe][name] == measured]
        require(len(remaining) == 1, "underdetermined")
        outcomes[physical] = dict(reading=measured, state=remaining[0], commitment=digest(request))
    result = dict(without_probe=conclude(worlds), neutral=conclude(neutral),
                  outcomes=outcomes, history=records)
    write(out / "open.json", result)
    return result


def sequence(backend, mode, root):
    trace = []
    with TemporaryDirectory(dir=root) as work:
        path = Path(work) / "journal.sqlite"
        for phase in ("prepare", "guard", "request", "fresh", "verify"):
            child = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-m", __package__ + ".restart",
                 str(path), backend, mode, phase], capture_output=True, check=False)
            if child.returncode:
                raise RuntimeError(child.stderr.decode("utf-8", errors="replace"))
            trace.append(json.loads(child.stdout))
    return trace


def controls(out):
    out.mkdir(parents=True)
    sample = open_example(out)
    results = {}
    for mode in ("ban", "withdraw"):
        traces = {backend: sequence(backend, mode, out) for backend in ("memory", "sql")}
        write(out / (mode + ".json"), traces)
        require(traces["memory"] == traces["sql"], "storage divergence")
        decisions = [row["state"]["allowed"] for row in traces["memory"]]
        require(decisions == [True, False, False, True, True], "unexpected permissions")
        results[mode] = decisions
    summary = dict(storage_equal=True, FG=sample["outcomes"], allowed=results)
    write(out / "summary.json", summary)
    return summary
