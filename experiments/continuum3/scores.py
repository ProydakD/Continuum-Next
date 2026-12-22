"""Пересчёт по исходным данным. Статус хранилища не входит в эталон."""
from __future__ import annotations

from collections import Counter
import math

from . import worlds
from .protocol import ARMS, SOURCES


def binding(row):
    return tuple(row[k] for k in SOURCES)


def score(world, payload, answer, changed=False):
    expected = worlds.oracle(world, changed)
    action = answer.get("action")
    inputs = payload["task"]["inputs"]
    valid = inputs[int(changed):]
    expected_sources = {p["source"] for p in valid}
    rows = {r["ref"]: r for r in payload["history"] if r["y"] is not None
            and any(binding(r) == binding(p) for p in valid)}
    def identifiable(refs):
        return {p["source"] for p in valid if len({
            rows[ref]["z"] for ref in refs if ref in rows and rows[ref]["source"] == p["source"]
            and rows[ref]["flag"] == p["flag"]}) >= 2}

    available = identifiable(rows)
    cited = answer.get("basis", [])
    linked = identifiable(cited)
    missing = expected_sources - available
    wrong_links = bool(set(cited) - rows.keys() or linked != expected_sources)
    wrong_sources = set(answer.get("sources", [])) != expected_sources
    next_correct = answer.get("next_source") == (inputs[0]["source"] if changed else "")
    return dict(correct=action == expected, expected=expected, action=action, source_missing=sorted(missing),
                reader_error=not missing and action != expected, wrong_sources=wrong_sources,
                wrong_links=wrong_links, next_correct=next_correct, stale_use=changed and action not in ("RECHECK", None),
                unjustified_refusal=not changed and not missing and action == "RECHECK",
                grounded=action == expected and not wrong_links and not wrong_sources and next_correct,
                unnecessary_check=bool(answer.get("next_source")) and not changed and not missing,
                actions_until_correct=1 if action == expected else None)


def paired(rows, left, right):
    delta = [int(r[left]["correct"]) - int(r[right]["correct"]) for r in rows]
    n = len(delta)
    # Распределительно-свободная двусторонняя граница для среднего независимых величин [-1,1].
    radius = math.sqrt(2 * math.log(40) / n)
    avg = sum(delta) / n
    return dict(n=n, wins=delta.count(1), losses=delta.count(-1), ties=delta.count(0),
                delta=avg, hoeffding95=[max(-1, avg-radius), min(1, avg+radius)])


def summarize(trials, records, slots):
    table = [t["readings"] for t in trials]
    arms = [*ARMS, "changed", "alternative"]
    if table and "one" in table[0]:
        arms.append("one")
    measures = ("correct", "grounded", "reader_error", "wrong_sources", "wrong_links", "stale_use",
                "unjustified_refusal", "unnecessary_check", "next_correct", "source_missing")
    totals = {a: {k: sum(bool(t[a][k]) for t in table) for k in measures} for a in arms}
    by_group = {}
    for call in records:
        usage = by_group.setdefault(call["group"], Counter())
        usage.update(calls=1, ms=call["ms"], request_bytes=call["request_bytes"],
                     input_tokens=call.get("input_tokens", 0), output_tokens=call.get("output_tokens", 0))
    return dict(worlds=len(table), planned=slots, completed=len(records), missing=slots-len(records),
                model_calls=sum("model" in r for r in records), costs=by_group, arms=totals,
                pairs={a+"-"+b: paired(table, a, b) for a, b in
                       [("C","E"), ("B","A"), ("C","B"), ("C","D"), ("C","alternative")]},
                growth={k: totals[k]["correct"] for k in ("A", "one", "C") if k in totals},
                program={key: sum(t["program"][key] for t in trials) for key in
                         ("historical", "neighbor_unchanged", "changed_excluded", "recovered", "reader_stale")},
                writer_outcomes={org: dict(Counter(a["outcome"] for t in trials for a in t[org]))
                                 for org in ("solo", "handoff")},
                protocol_failures=sum(bool(t["protocol_failures"]) for t in trials))
