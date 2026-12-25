"""Независимое перечисление допустимых показаний II через маски активных битов."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
import lzma

from .io import file_sha, keys, read, require, rows, same
from .synthetic import offsets


def possible(visible, masks):
    """Произвольные значения разрешены только если их не фиксирует исправное оборудование."""
    known = defaultdict(lambda: [0, 0])
    for h in visible["history"]:
        if h["active"]:
            known[h["origin"]][h["bit"]] |= masks[h["part"]]
    result = set()
    for omitted in list(known) + [None]:
        zeros = ones = 0
        for origin, (a, b) in known.items():
            if origin != omitted:
                zeros |= a
                ones |= b
        if zeros & ones:
            continue
        free = ((1 << len(masks)) - 1) ^ (zeros | ones)
        rest = free
        while True:
            result.add(ones | rest)
            if not rest:
                break
            rest = (rest - 1) & free
    return result


def proof(world):
    visible, hidden = world["visible"], world["private"]
    masks = {part: 1 << i for i, part in enumerate(visible["parts"])}
    actual = sum(masks[k] * bit for k, bit in hidden["bits"].items())
    allowed = possible(visible, masks)
    goal = visible["goal"]
    same(sorted(goal["order"]), sorted(masks), world["case"])
    require(visible["budget"] == 1 and visible["fault_limit"] == 1, world["case"])
    active = {(h["origin"], h["part"]): h["bit"] for h in visible["history"] if h["active"]}
    faults = {hidden["origins"][h["id"]] for h in visible["history"]
              if h["active"] and h["bit"] != hidden["bits"][h["part"]]}
    same(not faults, hidden["kind"] == "clean", world["case"], "physical faults")
    answer = goal["initial"] ^ (actual.bit_count() & 1)
    results = {bits: goal["initial"] ^ (bits.bit_count() & 1) for bits in allowed}
    readings = {None: (0, set(results.values()))}
    solvable = len(readings[None][1]) == 1
    for p in visible["probes"]:
        if p["kind"] == "trusted":
            mask = sum(masks[k] for k in p["parts"])
            observed = (mask & actual).bit_count()
            buckets = defaultdict(set)
            for bits, value in results.items():
                buckets[(mask & bits).bit_count()].add(value)
        else:
            observed = sum(active[p["origin"], k] for k in p["parts"])
            buckets = {observed: set(results.values())}
        same(hidden["outcomes"][p["id"]], observed, world["case"], p["id"])
        solvable |= bool(buckets) and all(len(v) == 1 for v in buckets.values())
        readings[p["id"]] = p["cost"], buckets.get(observed, set())
    metric = None
    if hidden["variant"] == "main":
        if not faults:
            metric = "II_guard"
        elif solvable:
            metric = "II"
    return dict(truth=answer, solvable=solvable, metric=metric, member=actual in allowed,
                faults=sorted(faults), **{k: hidden[k] for k in ("kind", "family", "variant", "access")}), readings


def stream(data, raw, expected, packed):
    source = raw / "II/events.jsonl"
    files = [source] if not packed and source.is_file() else sorted((data / "runs/II").glob("events-*.jsonl.xz"))
    hashed = sha256()
    for path in files:
        with (lzma.open if path.suffix == ".xz" else open)(path, "rb") as src:
            for line in src:
                hashed.update(line)
                yield json.loads(line)
    same(hashed.hexdigest(), expected, "II decompressed stream")


def evidence(data, raw, packet, *, packed=False):
    path = raw / "II.jsonl"
    same(file_sha(path), packet["raw_synthetic"]["II.jsonl"], path)
    assignments = data / "assignments/II"
    roster = read(assignments / "roster.json")
    arms = read(assignments / "arms.json")["arms"]
    locations = offsets(path)
    pending = {}
    counts = Counter()
    for item in rows(assignments / "trials.jsonl.xz"):
        key = item["project"], item["case"]
        trial = item["trial"]
        require(trial not in pending and key in locations, trial, key, "trial")
        pending[trial] = key, locations.pop(key)
        counts[key[0]] += 1
    keys(locations, [], "unassigned II")
    keys(counts, roster, "II roster")
    same(set(counts.values()), {42}, "II cases/project")
    unclosed = {}
    totals = defaultdict(Counter)
    cells = defaultdict(Counter)
    with path.open("rb") as worlds:
        for event in stream(data, raw, packet["raw_synthetic"]["II/events.jsonl"], packed):
            trial = event["trial"]
            arm = event["arm"]
            if trial not in unclosed:
                require(trial in pending, trial, "duplicate or unknown")
                key, location = pending.pop(trial)
                worlds.seek(location)
                expected, readings = proof(json.loads(worlds.readline()))
                unclosed[trial] = key, expected, readings, set(arms)
            key, expected, readings, todo = unclosed[trial]
            require(arm in todo, key, arm, "duplicate arm")
            todo.remove(arm)
            if not todo:
                del unclosed[trial]
            same(key, (event["project"], event["case"]), trial, arm)
            for attr, value in expected.items():
                same(event[attr], value, key, arm, attr)
            cost, options = readings[event["probe"]]
            leaf = next(iter(options)) if len(options) == 1 else None
            same((event["cost"], event["proof"]), (cost, leaf), key, arm, "proof")
            same(event["missing"], None, key, arm, "technical loss")
            accepted = event["accepted"]
            if accepted is not None:
                same((accepted, event["proposal"]), (leaf, leaf), key, arm, "controller")
            ok = accepted == leaf == expected["truth"] and expected["member"]
            same(event["solved"], ok, key, arm, "solved")
            metric = expected["metric"]
            if metric:
                column = cells[key[0], metric, arm, expected["family"]]
                column["n"] += 1
                column["success"] += ok
            label = "/".join([expected[k] for k in ("variant", "kind", "family", "access")] + [arm])
            group = totals[label]
            group["n"] += 1
            group["success"] += ok
            group["cost"] += cost
            group["solvable"] += expected["solvable"]
            group["paid"] += event["probe"] is not None
            group["wrong"] += accepted is not None and accepted != expected["truth"]
            group["unsupported"] += accepted is not None and not expected["member"]
            group["abstain"] += accepted is None
            group["false_charge"] += event["false_charge"]
            group["localized"] += event["localized"]
    keys(pending, [], "missing trial")
    keys(unclosed, [], "missing arm")
    panels = {}
    for metric in ("II", "II_guard"):
        panels[metric] = {}
        for project in roster:
            unit = {}
            for arm in arms:
                values = [cells[project, metric, arm, family] for family in ("mesh", "ring")]
                unit[arm] = [(v["success"], v["n"]) for v in values]
            panels[metric][project] = unit
    return panels, dict(trials=sum(counts.values()), events=sum(t["n"] for t in totals.values()), totals=totals)
