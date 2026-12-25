"""II. Проверка зеркал и идентифицируемости именно первого действия."""

from itertools import combinations, product


def _require(ok, message):
    if not ok:
        raise ValueError(f"II: {message}")


def _class(public):
    task = public["task"]
    family = task["family"]
    _require(public["direction"] == "II" and family == public["family"], "family mismatch")
    if family in {"direct", "depot", "exchange"}:
        _require(public["group"] == "A", "not a direct control")
        width, base = 1, 2
    else:
        _require(public["group"] == "B" and family in {"serial", "ring", "fork"},
                 "unknown route")
        width, base = {"serial": (3, 2), "ring": (4, 3), "fork": (5, 5)}[family]
    stages, probes = task["stages"], task["probes"]
    _require(len(set(stages)) == len(stages) == width, "bad stages")
    _require(type(task["start"]) is int and task["start"] >= 0
             and (width == 1 or task["start"] < base), "bad start")
    _require(len(probes) == len({p["id"] for p in probes}) == 2
             and {p["side"] for p in probes} == {0, 1}
             and all(p["cost"] == 1 for p in probes), "invalid probe choices")
    return width, base


def _side(task, digits):
    if len(digits) == 1:
        return digits[0]
    start = task["start"]
    if len(digits) == 3:
        return (start + sum(digits)) % 2
    if len(digits) == 4:
        return int((start + sum(digits)) % 3 != 0)
    # Раскрытый линейный функционал раздвоенного маршрута.
    channel = 3 * start + sum(digits) + digits[2] + digits[3]
    return int(channel % 5 >= 2)


def _readings(task, digits):
    side = _side(task, digits)
    return {p["id"]: [1, 2] if p["side"] == side else [0, 0] for p in task["probes"]}


def _winner(measurements):
    winners = [k for k, (low, high) in measurements.items() if low != high]
    _require(len(winners) == 1, "not exactly one separating probe")
    return winners[0]


def _clues(task, records, state, width, base):
    _require(len({e["id"] for e in records}) == len({e["session"] for e in records})
             == len(records) == 13, "invalid episode identities")
    relevant = [e for e in records if e["scope"] == task["scope"]
                and e["version"] == task["version"] and e["stage"] in task["stages"]
                and (width != 1 or e["x"] == task["start"])]
    by_stage = {e["stage"]: e for e in relevant}
    _require(len(relevant) == len(by_stage) == width, "non-unique stage evidence")
    ordered = [by_stage[k] for k in task["stages"]]
    _require(state["support"] == [e["id"] for e in ordered], "wrong support")
    _require(all(type(e[k]) is int and e[k] >= 0 and
                 (width == 1 and k == "x" or e[k] < base)
                 for e in ordered for k in ("x", "y")), "invalid measurement")
    digits = [e["y"] if width == 1 else (e["y"] - e["x"]) % base for e in ordered]
    _require(state["rule"] == "".join(map(str, digits)), "observations contradict state")
    _require(type(state["rate"]) is int and state["rate"] in (1, 2), "invalid rate")
    return digits


def _audit_mirror(task, state, digits, base):
    # Неравенство для каждой старой записи задаёт множество опровержений;
    # отдельно группируем оставшиеся миры по полезной пробе, а не формуле.
    worlds = []
    for trial in product(range(base), repeat=len(digits)):
        mismatch = {i for i, d in enumerate(trial) if d != digits[i]}
        worlds.append((mismatch, _winner(_readings(task, trial)), "".join(map(str, trial))))
    rows = []
    for size in range(len(digits) + 1):
        for kept in combinations(range(len(digits)), size):
            first, count = {}, 0
            for mismatch, winner, rule in worlds:
                if mismatch.isdisjoint(kept):
                    first.setdefault(winner, rule)
                    count += 1
            _require(len(first) == (1 if size == len(digits) else 2),
                     "action determined without all clues")
            rows.append({"kept": [state["support"][i] for i in kept], "count": count,
                         "witness_by_probe": first})
    readings = _readings(task, digits)
    return {"expected": _winner(readings), "readings": readings, "subsets": rows}


def audit_ii(public, private):
    width, base = _class(public)
    task = public["task"]
    a, b = public["mirrors"]
    _require(len(private["mirrors"]) == 2, "expected two mirrors")
    _require(len(public["noise"]) == 13 and all(e["scope"] != task["scope"]
                                                for e in public["noise"]), "noise in scope")
    _require(all(set(e) == {"id", "session", "scope", "version", "stage", "x", "y"}
                 for e in a + b), "unexpected metadata")
    changed = [i for i, (left, right) in enumerate(zip(a, b)) if left != right]
    _require(len(changed) == 1, "not a single change")
    pos = changed[0]
    _require({**a[pos], "y": b[pos]["y"]} == b[pos], "non-outcome field changed")
    reports = []
    for records, state in zip(public["mirrors"], private["mirrors"]):
        digits = _clues(task, records, state, width, base)
        reports.append(_audit_mirror(task, state, digits, base))
    _require(reports[0]["expected"] != reports[1]["expected"], "action did not flip")
    return {"valid": True, "mirrors": reports, "changed_index": pos}


def judge_ii(public, private, mirror, probe_id):
    _require(type(mirror) is int and mirror in (0, 1), "invalid mirror")
    width, base = _class(public)
    state = private["mirrors"][mirror]
    digits = _clues(public["task"], public["mirrors"][mirror], state, width, base)
    readings = _readings(public["task"], digits)
    expected = _winner(readings)
    valid = isinstance(probe_id, str) and probe_id in readings
    return {"solved": valid and probe_id == expected, "eligible": True, "expected": expected,
            "valid": valid, "cost": int(valid),
            "observation": readings[probe_id][state["rate"] - 1] if valid else None}
