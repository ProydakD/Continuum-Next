"""Вторичные разрезы VI. Не меняют ни судейство, ни первичную статистику."""
from collections import Counter
from datetime import datetime
from decimal import Decimal
from statistics import median

from .audit import read, require, sha, stream, unique
from .vi_checkpoint import ROLES


def check_times(clock, pins):
    """Файловые отметки координатора — контроль порядка, не внешнее заверение."""
    marks = clock["rows"]
    require(marks.keys() == pins.keys() and pins, "incomplete submission times")
    for label, item in marks.items():
        require(item["first"] == pins[label]
                and item["first_ns"] <= clock["grade_started"] <= clock["all_pinned"]
                <= item["grade_ns"] <= clock["outcome_file"] <= clock["grade_finished"],
                "VI submission or judge order")


def comparison(left, right):
    """Первое видимое расхождение инструментов, не причинная атрибуция."""
    require((left["project"], left["role"], left["world"]) ==
            (right["project"], right["role"], right["world"]), "not a VI pair")
    a, b = left["sequence"], right["sequence"]
    first = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
    if first is None and len(a) != len(b):
        first = min(len(a), len(b))
    return dict(project=left["project"], role=left["role"], arms=[left["branch"], right["branch"]],
                same_initial_body=left["body"] == right["body"], same_history=left["history"] == right["history"],
                first_distinct_action_or_output=first, same_patch=left["patch"] == right["patch"],
                result=str(left["accepted"]) + str(right["accepted"]))


def _ns(iso):
    stamp = datetime.fromisoformat(iso)
    return int(stamp.timestamp()) * 1_000_000_000 + stamp.microsecond * 1_000


def observations(folder):
    from ..development.analysis import one_trial, validate_calls

    tables = folder / "tables"
    pins = read(tables / "pins.json")
    clock = read(folder / "first-submissions.json")
    require(sha(tables / "pins.json") == clock["pin_file"], "submission time record mismatch")
    check_times(clock, pins)
    roster = read(tables / "roster.json")
    trials = unique(stream(tables / "trials.jsonl"), "label")
    series = read(tables / "freeze.json")["series"]
    calls = validate_calls(roster, stream(tables / "calls.jsonl"), series)
    require(pins.keys() == trials.keys() == roster.keys(), "missing VI observation")
    requests = {}
    for label, slot in roster.items():
        attempt = trials[label]
        fact = one_trial(slot, attempt, calls[label], pins[label])
        steps = sorted(calls[label], key=lambda x: x["sent"])
        when = clock["rows"][label]
        start = _ns(steps[0]["sent"])
        require(_ns(steps[-1]["finished"]) <= when["first_ns"], "VI timestamp before final tool result")
        record = dict(label=label, role=slot["role"], project=slot["project"], world=slot["world"],
                      branch=slot["branch"], body=slot["body_hash"], history=attempt["history_sha256"],
                      first_useful=bool(fact["useful"]), last_action=attempt["first"]["action"],
                      accepted=fact["accepted"], reason=fact["reason"], patch=attempt["first"]["patch_sha256"],
                      submitted=fact["submit"], complete=fact["complete"], steps=fact["calls"],
                      records=fact["records"], history_bytes=fact["history_bytes"],
                      usd=str(fact["known"]), tokens=dict(fact["tokens"]),
                      memory_ns=fact["memory_ns"], setup_ns=fact["setup_ns"], tool_ns=fact["tool_ns"],
                      grade_ns=fact["grade_ns"], api_ms=fact["api_ms"], active_ms=fact["elapsed_ms"],
                      to_submission_ms=(when["first_ns"] - start) / 1e6 if fact["submit"] else None,
                      to_grade_ms=(when["grade_ns"] - start) / 1e6,
                      sequence=[[x["action"], x["output"], x["patch"]] for x in attempt["actions"]])
        key = slot["role"], slot["project"], slot["branch"]
        require(key not in requests and not fact["charge_unknown"], "incomplete case or cost")
        requests[key] = record
    return requests


def breakdown(folder):
    table = observations(folder)
    branches = ("FULL", "SQL", "EMPTY", "NOTE", "LOCAL")
    families = read(folder / "tables/families.json")
    summary = read(folder / "tables/summary.json")
    pairs, groups = [], {}
    for role in ROLES:
        groups[role] = {}
        for arm in branches:
            rows = [table[role, p, arm] for p in families]
            accepted = [r for r in rows if r["accepted"]]
            known = sum(Decimal(r["usd"]) for r in rows)
            evidence = summary[role]["arms"][arm]
            require(len(accepted) == evidence["passed"] and known == Decimal(evidence["known_usd"]),
                    "VI branch mismatch")
            actions = Counter(s[0] for r in rows for s in r["sequence"])
            groups[role][arm] = dict(actions=dict(actions),
                                     median_elapsed_to_pass_ms=median(r["to_grade_ms"] for r in accepted)
                                     if accepted else None,
                                     median_to_first_submit_ms=median(r["to_submission_ms"] for r in rows
                                                                      if r["submitted"])
                                     if evidence["submitted"] else None)
        for a, b in (("FULL", "SQL"), ("FULL", "EMPTY"), ("EMPTY", "LOCAL")):
            group = [comparison(table[role, p, a], table[role, p, b]) for p in families]
            counts = Counter(pair["result"] for pair in group)
            require(counts == Counter(summary[role]["paired"][a + "-" + b]), "VI pair mismatch")
            pairs.extend(group)
    return dict(by_assignment=[table[k] for k in sorted(table)], pairs=pairs, groups=groups)
