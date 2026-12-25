"""Вторичная сверка VI: один результат инструмента возможен при разных аргументах.

Проверяем связи между проекциями. Исходные байты задач и аргументов
из хешей не восстанавливаются, для их сверки требуются закрытые записи.
"""
from collections import defaultdict
from itertools import zip_longest
import re

from .audit import read, require, sha, stream, unique
from .roster import digest


TOOLS = {"read": "read_file", "edit": "replace_text", "test": "run_visible_tests",
         "submit": "submit_patch", "abstain": "clarify", "unmatched": "replace_text"}


def task_links(temporal, roster, links):
    """Связать отпечатки байтов файла и JSON-содержимого, не приравнивая их."""
    cases = unique((r for r in temporal if r["split"] == "final"), "case")
    require(cases.keys() == links.keys() == {r["world"] for r in roster.values()}, "VI case mismatch")
    for slot in roster.values():
        case = cases[slot["world"]]
        expected = dict(family=case["family"], source_sha256=case["task_sha256"],
                        task_digest=slot["task_digest"])
        require(slot["project"] == case["family"] and links[slot["world"]] == expected,
                "VI case fingerprint")


def call_input(step, entry):
    name = entry["tool"]
    fingerprint = entry["arguments_sha256"]
    require(entry["dispatch"] == step["dispatch"] and entry["receipt"] == step["receipt"],
            "VI invocation receipt")
    valid_tool = (name in ("read_file", "replace_text") if step["action"] == "denied"
                  else name is not None and name == TOOLS.get(step["action"]))
    require(valid_tool and re.fullmatch("[0-9a-f]{64}", fingerprint), "VI invocation type or digest")
    if step["action"] in ("submit", "test"):
        require(fingerprint == digest({}), "VI nonempty arguments")
    return name, fingerprint


def difference(a, b):
    """Номер первого различия от нуля, включая выход за конец короткой цепочки."""
    return next((i for i, (x, y) in enumerate(zip_longest(a, b)) if x != y), None)


def crosscheck(data):
    folder = data / "continuation/VI"
    tables = folder / "tables"
    extra = read(folder / "trace-links.json")
    require(extra["seal"] == sha(folder / "outcomes.json"), "VI supplemental seal")
    roster = read(tables / "roster.json")
    temporal = read(data / "assignments/locks/VI-temporal.json")["items"]
    task_links(temporal, roster, extra["tasks"])
    invocations = unique(extra["invocations"], "dispatch")
    groups = defaultdict(dict)
    trials = unique(stream(tables / "trials.jsonl"), "label")
    require(trials.keys() == roster.keys(), "VI trial coverage")
    for label, slot in roster.items():
        steps = trials[label]["actions"]
        inputs, outputs = [], []
        for step in steps:
            entry = invocations.pop(step["dispatch"], None)
            require(entry, "VI missing invocation")
            inputs.append(call_input(step, entry))
            outputs.append((step["action"], step["output"], step["patch"]))
        group = groups[slot["project"], slot["world"], slot["role"]]
        require(slot["branch"] not in group, "VI repeated branch")
        group[slot["branch"]] = inputs, outputs, trials[label]["records"]
    require(not invocations, "VI unused invocation")
    rows = read(tables / "freeze.json")["inputs"]
    memories = {tuple(r["group"]): r for r in rows}
    require(len(rows) == len(memories) and groups.keys() == memories.keys(), "VI memory comparisons")
    result = []
    for key, group in sorted(groups.items()):
        require(group["EMPTY"][2] == group["LOCAL"][2] == 0, "VI unexpected history")
        for a, b, history in (("FULL", "SQL", memories[key]["first_different_record"]),
                              ("FULL", "EMPTY", 0 if group["FULL"][2] else None),
                              ("LOCAL", "EMPTY", None)):
            result.append(dict(family=key[0], role=key[2], contrast=a + "-" + b, history=history,
                               tool=difference(group[a][0], group[b][0]),
                               result=difference(group[a][1], group[b][1])))
    return result
