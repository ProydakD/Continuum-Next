"""Три локальных контроллера на видимом входе. Никаких запросов к моделям или Store."""

import gzip
import json
from dataclasses import dataclass, replace
from itertools import product
from zipfile import ZipFile

from .protocol import Candidate, METHODS, Snapshot, digest, eligible, require

BRANCHES = {"I": ("LINK", "LAST"), "II": ("PROV", "SPLIT"), "IV": ("FULL", "INDEX")}


def load_choices(study, path, baseline=None):
    """Только уже зафиксированная первая проба. Даже при повторном прогоне не читаем оценку судьи."""
    primary, default = BRANCHES[study]
    selected = (primary, baseline or default)
    catalog = {}

    def add(identity, value):
        require(identity not in catalog, "duplicate_journal_entry")
        catalog[identity] = value

    if study == "I":
        with gzip.open(path, "rt", encoding="utf-8") as source:
            for row in map(json.loads, source):
                traces = [row["runs"][name]["trace"] for name in selected]
                for step, pair in enumerate(zip(*traces, strict=True)):
                    add((row["project"], row["case"], step), tuple(trace[0] for trace in pair))
    elif study == "II":
        require(selected[0] != selected[1], "same_branches")
        with open(path, encoding="utf-8") as source:
            for row in map(json.loads, source):
                if row["arm"] not in selected:
                    continue
                choices = catalog.setdefault((row["project"], row["case"], 0), {})
                require(row["arm"] not in choices, "duplicate_journal_entry")
                choices[row["arm"]] = row["probe"]
        return {key: tuple(pair[name] for name in selected) for key, pair in catalog.items()}
    else:
        with ZipFile(path) as archive:
            for member in archive.namelist():
                with archive.open(member) as source:
                    for row in map(json.loads, source):
                        pair = [row["runs"][name + ":1"]["measured"] for name in selected]
                        add((row["project"], row["case"], 0),
                            tuple(measures[0]["probe"] if measures else None for measures in pair))
    return catalog


@dataclass(frozen=True)
class Frame:
    snapshot: Snapshot
    candidates: tuple[Candidate, ...]
    native: int | None
    baseline: int | None
    # Только локально. Для II это все допустимые миры до запроса, а не скрытая истина.
    possibilities: tuple[tuple[int, ...], ...] = ()


def _option(s, key, cost, fields, **flags):
    return Candidate(key, METHODS[s.study], s.scope, s.version, s.condition, cost, fields, **flags)


def link_key(v):
    return tuple(v[k] for k in ("source", "target", "invert", "version", "revision", "condition"))


def channel(visible, history, nonce, step):
    v = visible["current"]
    matching = [h["channel"] ^ v["invert"] for h in visible["history"]
                if all(h[k] == v[k] for k in ("source", "group", "version", "condition"))]
    analogy = matching[0] if len(matching) == 1 else None
    hits = [key for link, group, key, old, _ in history if link == link_key(v) and key is not None]
    group_hits = [key == old for link, group, key, old, _ in history
                  if group == v["group"] and old is not None and key is not None]
    s = Snapshot("I", digest([v["target"], v["object"]]), v["revision"], v["condition"],
                 digest([visible, history]), nonce, ((sum(group_hits), len(group_hits)),),
                 allowed=v["allowed"], remaining=2, max_age=step + 1)
    pool = tuple(_option(s, k, v["prices"][k], (
        -1 if analogy is None else int(k == analogy), hits.count(k), len(hits),
        int(hits[-1] == k) if hits else -1), age=step + 1) for k in range(2))
    if not v["allowed"]:
        return Frame(s, pool, None, None)
    last = hits[-1] if hits else (analogy if analogy is not None else 0)
    # Отдельная локальная политика для автономной демонстрации без файла решений LINK.
    first = max(range(2), key=lambda k: ((1 + hits.count(k) + int(k == analogy)) / v["prices"][k],
                                         k == last))
    return Frame(s, pool, first, last)


def reserve(v, history, nonce, step):
    signal = v["signal"]
    table = {(h["group"], h["cue"]): h["before"] ^ h["after"] for h in v["history"]}
    swaps = (-1,) if signal is None else tuple(
        table[(group, cue)] for group, cue in zip(v["path"], signal, strict=True))
    s = Snapshot("IV", digest([v["scope"], v["task"]]), v["version"], v["slice"],
                 digest(v), nonce, (swaps,), allowed=v["allowed"])
    pool = tuple(_option(s, k, 1, (int(v["old"] == k),)) for k in range(2))
    first = v["old"] ^ (sum(swaps) % 2 if signal is not None else 0)
    return Frame(s, pool, first if v["allowed"] else None, first if v["allowed"] else None)


def bit_sum(v, history, nonce, step):
    parts = {p: i for i, p in enumerate(v["parts"])}
    origins = {}
    seen = {}
    for h in v["history"]:
        if h["active"] is True:
            source = origins.setdefault(h["origin"], len(origins))
            key = (source, parts[h["part"]])
            require(seen.setdefault(key, h["bit"]) == h["bit"], "inconsistent_copy")
    readings = tuple((origin, i, bit) for (origin, i), bit in sorted(seen.items()))
    worlds = tuple(bits for bits in product(range(2), repeat=len(parts))
                   if len({origin for origin, i, bit in readings if bits[i] != bit}) <= v["fault_limit"])
    goals = {sum(bits) % 2 for bits in worlds}
    stop = "inconsistent" if not goals else "already_proved" if len(goals) == 1 else ""
    s = Snapshot("II", digest(v["parts"]), "xor-v1", digest(v["goal"]), digest(v), nonce,
                 ((len(parts), v["fault_limit"]), *readings), remaining=v["budget"], stop=stop)
    pool = tuple(_option(s, k, p["cost"], tuple(parts[i] for i in p["parts"]),
                         prerequisites=p["kind"] == "trusted" and p["origin"] not in origins)
                 for k, p in enumerate(v["probes"]))
    options, _ = eligible(s, pool)
    scores = {}
    for c in options:
        buckets = {}
        for bits in worlds:
            bucket = buckets.setdefault(sum(bits[i] for i in c.fields), [0, 0])
            bucket[sum(bits) % 2] += 1
        # Число пар с разной целью, которые останутся неразличимы.
        left = sum(a * b for a, b in buckets.values())
        separated = sum(b[0] for b in buckets.values()) * sum(b[1] for b in buckets.values()) - left
        scores[c.key] = (left, -separated / c.cost, c.cost, c.key)
    first = min(scores, key=scores.get, default=None)
    split = min(scores, key=lambda k: scores[k][1:], default=None)
    return Frame(s, pool, first, split, worlds)


def plan(study, visible, history, nonce, step, logged=None):
    frame = {"I": channel, "II": bit_sum, "IV": reserve}[study](visible, history, nonce, step)
    if logged is None:
        return frame
    pool, _ = eligible(frame.snapshot, frame.candidates)
    keys = {c.key for c in pool}
    identity = list(range(2)) if study == "I" else (
        [p["id"] for p in visible["probes"]] if study == "II" else visible["probes"])
    choices = tuple(identity.index(key) if key is not None else None for key in logged)
    require(all(key is None or key in keys for key in choices), "journal_not_admissible")
    return replace(frame, native=choices[0], baseline=choices[1])


def xor_result(bits, visible):
    return (sum(bits) % 2) ^ visible["goal"]["initial"]


def filtered_goals(frame, visible, c=None, observed=None):
    return {xor_result(bits, visible) for bits in frame.possibilities
            if c is None or sum(bits[i] for i in c.fields) == observed}


def execute(frame, visible, first, measure):
    """Получение ответа исключительно после фиксации выбора; допуск заново перед каждой пробой."""
    s = frame.snapshot
    result = dict(first=first, measurements=[], cost=0, decision=None)
    if s.study == "II" and s.stop == "already_proved":
        result["decision"], = filtered_goals(frame, visible)
        return result
    key = first
    while key is not None:
        options, _ = eligible(s, frame.candidates)
        selected = next((c for c in options if c.key == key), None)
        require(selected is not None, "forbidden_execution")
        value = measure(key)
        result["measurements"].append(dict(key=key, observation=value))
        result["cost"] += selected.cost
        s = replace(s, used=(*s.used, key), remaining=s.remaining - 1)
        if s.study == "I":
            if value == "fresh":
                result["decision"] = key
            elif value in {"empty", "timeout"}:
                rest, _ = eligible(s, frame.candidates)
                if rest:
                    key = rest[0].key
                    continue
        elif s.study == "IV":
            if value["status"] == "fresh" and type(value["reserve"]) is int:
                available = min(n // k for n, k in zip(visible["stock"], visible["kit"], strict=True))
                result["decision"] = "confirm" if available - value["reserve"] >= visible["demand"] else "reject"
        elif type(value) is int:
            goals = filtered_goals(frame, visible, selected, value)
            if len(goals) == 1:
                result["decision"], = goals
        break
    return result


def update_link(history, frame, visible, result):
    if result["measurements"]:
        v = visible["current"]
        old = next((c.key for c in frame.candidates if c.fields[0] == 1), None)
        history.append((link_key(v), v["group"], result["decision"], old, digest(result["measurements"])))
