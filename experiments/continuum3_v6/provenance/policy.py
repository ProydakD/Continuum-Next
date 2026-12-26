"""Решатели I. Никаких вводов, кроме публичного снимка и собственных квитанций."""
from collections import defaultdict
from fractions import Fraction
from itertools import combinations, product
from typing import NamedTuple

BASES = ("MERGE", "INFLUENCE", "SPLIT", "COVER")
ARMS = ("TRACE", *BASES, "NO_LINK", "LEGACY_ID", "REFUSE", "SQL")


class World(NamedTuple):
    bits: dict
    groups: dict
    fault: str | None
    outcome: int


def evaluate(goal, bits):
    if isinstance(goal, str):
        return bits[goal]
    op, left, right, *tail = goal
    a = evaluate(left, bits)
    if op == "if":
        return evaluate(right if a else tail[0], bits)
    b = evaluate(right, bits)
    return {"or": a | b, "and": a & b, "xor": a ^ b}[op]


def lineage(visible):
    """Проверяем DAG до свёртки. Слияние публикаций не добавляет измерителей."""
    runs = {run["id"]: run for run in visible["runs"]}
    if len(runs) != len(visible["runs"]):
        raise ValueError("ambiguous run id")
    parents = {row["id"]: row["parents"] for row in visible["publications"]}
    if len(parents) != len(visible["publications"]) or parents.keys() & runs.keys():
        raise ValueError("ambiguous publication id")
    roots = {key: {key} for key in runs}
    remaining = set(parents)
    while remaining:
        ready = {p for p in remaining if parents[p] and set(parents[p]) <= roots.keys()}
        if not ready:
            raise ValueError("broken or cyclic publication")
        for p in ready:
            roots[p] = set.union(*(roots[k] for k in parents[p]))
        remaining -= ready
    return {p: sorted(roots[p]) for p in parents}


def hypotheses(visible, legacy=False):
    """Гипотеза сбоя → допустимые биты каждого поля → допустимые группы отдельных запусков."""
    runs = visible["runs"]
    sources = {r["id"]: [r["id"]] if legacy else r["groups"] for r in runs}
    groups = sorted({g for choices in sources.values() for g in choices})
    for fault in [None, *groups]:
        options = {fact: {0, 1} for fact in visible["facts"]}
        for run in runs:
            options[run["fact"]] &= {run["value"] ^ (g == fault) for g in sources[run["id"]]}
        for bits in product(*(sorted(values) for values in options.values())):
            truth = dict(zip(options, bits))
            choices = {r["id"]: [g for g in sources[r["id"]]
                                 if r["value"] ^ truth[r["fact"]] == (g == fault)] for r in runs}
            for roots in product(*choices.values()):
                if fault is None or fault in roots:
                    yield World(truth, dict(zip(choices, roots)), fault, evaluate(visible["goal"], truth))


def response(probe, world):
    if probe["kind"] == "link":
        return world.groups[probe["run"]]
    if probe["kind"] == "measure":
        return world.bits[probe["fact"]]
    if probe["kind"] == "group":
        return sum(world.bits[f] for f in probe["facts"]) % 2
    raise ValueError("unknown probe type")


def identity(probe):
    if probe["kind"] == "link":
        return "link", probe["run"]
    if probe["kind"] == "measure":
        return "measure", (probe["fact"],)
    if probe["kind"] != "group" or len(set(probe["facts"])) != len(probe["facts"]):
        raise ValueError("invalid group")
    return "measure", tuple(sorted(probe["facts"]))


def unique(values):
    possible = set(values)
    return list(possible) if len(possible) == 1 else []


def pairs(worlds):
    count = sum(w.outcome for w in worlds)
    return count * (len(worlds) - count)


def trace(worlds, online, probes, budget):
    # Равновесная модель выбора: у реестра два состояния, у миров одинаковый вес.
    # Это только критерий планирования. Допуск по доказательству, без весов.
    def visit(samples, menu, funds):
        if not pairs([w for w, _ in samples]):
            return len(samples), 0, None, {}
        best = (0, 0, None)
        forecast = {}
        for probe in menu:
            cost = probe["cost"]
            if cost > funds:
                continue
            bins = defaultdict(list)
            for w, online in samples:
                result = response(probe, w) if online or probe["kind"] != "link" else None
                bins[result].append((w, online))
            if len(bins) == 1:
                continue
            solved, expense = 0, cost * len(samples)
            rest = [q for q in menu if q != probe]
            for subset in bins.values():
                count, spent, _, _ = visit(subset, rest, funds - cost)
                solved += count
                expense += spent
            forecast[probe["id"]] = dict(proofs=solved, expense=expense, total=len(samples))
            if (solved, -expense) > (best[0], -best[1]):
                best = solved, expense, probe
        return *best, forecast

    _, _, selected, forecast = visit(list(product(worlds, online)), probes, budget)
    return selected, forecast


def baseline(arm, v, worlds, probes, funds):
    varying = {fact for fact in v["facts"] if len({w.bits[fact] for w in worlds}) > 1}
    fresh = [p for p in probes if p["kind"] == "measure" and p["fact"] in varying]
    if arm == "SPLIT":
        scores = {}
        for p in probes:
            bins = defaultdict(list)
            for w in worlds:
                bins[response(p, w)].append(w)
            separated = pairs(worlds) - sum(pairs(b) for b in bins.values())
            if separated:
                scores[p["id"]] = separated
        options = [p for p in probes if p["id"] in scores]
        best = max(options, key=lambda p: (Fraction(scores[p["id"]], p["cost"]), -p["cost"]),
                   default=None)
        return best, dict(separated_if_answered=scores)
    influence = {f: sum(evaluate(v["goal"], {**w.bits, f: 1 - w.bits[f]}) != w.outcome
                        for w in worlds) for f in varying}
    if arm == "MERGE":
        # Если все спорные запуски на одном приборе, разные ID ничего не добавляют.
        # Только независимые повторы; в приоритете полностью согласные слабые поля.
        confirmed = defaultdict(set)
        for r in v["runs"]:
            if len(r["groups"]) == 1:
                confirmed[r["fact"]].add(r["groups"][0])
        weak = sorted(f for f in varying if len(confirmed[f]) < 2)
        return next((p for p in fresh if p["fact"] in weak), None), dict(merged=weak)
    if arm == "INFLUENCE":
        return max(fresh, key=lambda p: influence[p["fact"]], default=None), dict(influence=influence)
    if arm == "COVER":
        components = {f for f, n in influence.items() if n} or varying
        trusted = [p for p in probes if p["kind"] != "link"]
        plans = []
        for count in range(1, min(len(trusted), funds // 2) + 1):
            for subset in combinations(trusted, count):
                cost = sum(p["cost"] for p in subset)
                if cost <= funds:
                    cover = {f for p in subset for f in p.get("facts", [p.get("fact")])}
                    plans.append((len(components - cover), cost, subset))
        if not plans:
            return None, dict(components=sorted(components))
        missing, cost, subset = min(plans, key=lambda x: x[:2])
        return subset[0], dict(components=sorted(components), missing=missing, cost=cost)
    raise ValueError(arm)


def decide(arm, visible, receipts):
    roots = lineage(visible)
    menu = {q["id"]: q for q in visible["actions"]}
    if len(menu) != len(visible["actions"]) or len(set(map(identity, menu.values()))) != len(menu):
        raise ValueError("aliased action")
    worlds = list(hypotheses(visible, legacy=arm == "LEGACY_ID"))
    funds, online = visible["budget"], [False, True]
    for receipt in receipts:
        p = menu.pop(receipt["id"])
        funds -= p["cost"]
        value = receipt["reply"]
        if p["kind"] == "link":
            online = [value is not None]
            if value is None:
                continue
        worlds = [w for w in worlds if response(p, w) == value]
    if funds < 0:
        raise ValueError("over budget")
    options = sorted({w.outcome for w in worlds})
    answer = options[0] if len(options) == 1 else None
    prediction, request = {}, None
    if len(options) > 1 and arm not in ("LEGACY_ID", "REFUSE"):
        probes = sorted((p for p in menu.values() if p["cost"] <= funds and
                         (p["kind"] != "link" or (arm != "NO_LINK" and True in online))),
                        key=identity)
        if arm in BASES:
            request, prediction = baseline(arm, visible, worlds, probes, funds)
        elif arm in ("TRACE", "SQL", "NO_LINK"):
            request, prediction = trace(worlds, online, probes, funds)
        else:
            raise ValueError(arm)
    groups = {}
    if arm != "REFUSE":
        for run in visible["runs"]:
            claim = unique(w.groups[run["id"]] for w in worlds)
            if claim:
                groups[run["id"]] = claim[0]
    proposal = None
    if worlds and arm != "REFUSE" and request is None:
        votes = sum(w.outcome for w in worlds)
        if 2 * votes != len(worlds):
            proposal = int(2 * votes > len(worlds))
    if not worlds:
        reason = "contradiction"
    elif request:
        reason = "probe"
    elif arm == "REFUSE":
        reason = "refuse"
    elif answer is not None:
        reason = "proved"
    else:
        reason = "insufficient"
    return dict(action=request, forecast=prediction, proposal=proposal, reason=reason,
                decision=proposal if answer == proposal else None, alternatives=options,
                groups=groups, fault=[] if arm == "REFUSE" else unique(w.fault for w in worlds),
                worlds=len(worlds), remaining=funds, publications=len(roots))
