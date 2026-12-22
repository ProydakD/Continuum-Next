"""Следующая парная проверка: только подготовка синтетических входов и контроль без сети."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from random import Random

from . import budget, cycle, public, reader, score, trial, worlds
from .protocol import ROOT, digest, encode, generate, load, require, save, versions

EXPERIMENT = "continuum.transfer/2/binding-clarity/1"
BEFORE = "Always list the bindings you can determine in input order"
AFTER = "In input order, list only bindings with matching evidence"


def design():
    # 3 мира на каждую комбинацию. Очерёдность сбалансирована и по семейству, и по позиции.
    cells = [(family, pos, replica < 1 + (i == pos)) for i, family in enumerate(worlds.FAMILIES)
             for pos in (0, 1) for replica in range(3)]
    Random(EXPERIMENT).shuffle(cells)
    for i, (family, pos, first) in enumerate(cells):
        world = dict(seed=digest([EXPERIMENT, i]), family=family, changed_index=pos)
        yield dict(world=world, commitment=digest(worlds.generate(**world)),
                   order=["original", "explicit"] if first else ["explicit", "original"])


def inputs(world, trace):
    trial.audit_trace(world, trace)
    packet = cycle.packets(world, trace, complete=True)["changed"]
    original = reader.request(packet)
    text = original["instructions"]
    require(text.count(BEFORE) == 1 and len(BEFORE) == len(AFTER), "wording drift")
    explicit = dict(original, instructions=text.replace(BEFORE, AFTER))
    require(encode(original).replace(BEFORE, AFTER) == encode(explicit), "different inputs")
    return dict(original=original, explicit=explicit)


def controls(world, body):
    # Интерпретации при фиксированном решении. Это не симуляция влияния текста на модель.
    packet = json.loads(body["input"])
    q, rows = packet["question"], packet["history"]
    answer = public.Mechanism().read(q, rows, packet["rules"])
    all_bindings = [public.binding(entry) for entry in q["inputs"]]
    all_refs = [r["id"] for r in rows]
    altered = dict(supported=answer, all_bindings=dict(answer, bindings=all_bindings),
                   old_refs=dict(answer, basis=all_refs), empty_refs=dict(answer, basis=[]),
                   first=dict(answer, next_source=q["inputs"][0]["source"]))
    scores = {name: score.assess(world, q, rows, a) for name, a in altered.items()}
    require(scores["supported"]["protocol_ok"] and not scores["supported"]["goal_ok"]
            and not scores["all_bindings"]["bindings_ok"] and scores["all_bindings"]["basis_ok"]
            and not scores["all_bindings"]["stale_use"] and scores["old_refs"]["stale_use"]
            and not scores["empty_refs"]["basis_ok"], "insensitive controls")
    return scores


def check(folder, prepare):
    specs = list(design())
    previous = ROOT / "artifacts/continuum3-v2"
    earlier = {s["world"]["seed"] for name in ("open", "selection", "final", "organization", "reader")
               for s in load(previous / name / "plan.json")["worlds"]}
    seeds = {s["world"]["seed"] for s in specs}
    require(len(earlier) == 100 and len(seeds) == 12 and not earlier & seeds, "overlap")
    if prepare:
        folder.mkdir(exist_ok=False)
    commitments, slots, passed = [], [], Counter()
    for i, spec in enumerate(specs):
        world = generate(spec)
        path = folder / f"snapshot-{i:02}.json.gz"
        trace = trial.reference(spec) if prepare else load(path)["trace"]
        bodies = inputs(world, trace)
        scores = controls(world, bodies["original"])
        require(scores == controls(world, bodies["explicit"]), "scoring depends on prompt")
        passed.update({name: row["protocol_ok"] for name, row in scores.items()})
        record = dict(trace=trace, requests=bodies, controls=scores)
        if prepare:
            save(path, record)
        require(encode(load(path)) == encode(record), "snapshot drift")
        commitments.append(digest(record))
        slots.extend(dict(request=bodies[arm]) for arm in spec["order"])
    require(passed == dict(supported=12, all_bindings=0, old_refs=0, empty_refs=0, first=6), "wrong controls")
    require(len(list(folder.glob("snapshot-*.json.gz"))) == 12, "extra snapshots")
    plan = dict(**versions("bindings", "trial", "reader", "executor", "worker", "metrics", "budget"),
                name=EXPERIMENT, worlds=specs, snapshots=commitments, previous_worlds=len(earlier),
                wording=[BEFORE, AFTER], metric="paired protocol_ok explicit minus original",
                secondary=["bindings_ok", "basis_ok", "next_ok", "stale_use"],
                hypothetical_budget=budget.estimate(24), offline_only=True,
                wire=reader.preflight(slots), passed=passed)
    if prepare:
        save(folder / "plan.json", plan)
    require(encode(load(folder / "plan.json")) == encode(plan), "plan drift")
    return dict(plan=digest(plan), offline_only=True, wire=plan["wire"], passed=passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "audit"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(encode(check(args.folder, args.command == "prepare")))
