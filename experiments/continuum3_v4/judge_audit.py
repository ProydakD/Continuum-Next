"""III–IV. Сверка всего назначенного потока до открытия участнику."""

from itertools import accumulate

from .judge_events import _iii, _iv, _require


def audit_iii(public, private):
    tasks = public["tasks"]
    _require(public["direction"] == "III" and len(tasks) == len(private["tasks"]) == 512,
             "III: incomplete trajectory")
    checkpoints = {"32", "64", "128", "256", "512"}
    _require(public["snapshots"].keys() == private["snapshots"].keys() == checkpoints,
             "III: incomplete snapshots")
    ids, blocked = set(), set()
    versions, bits, sources, blocks, events = {}, {}, {}, {}, {}

    def inspect(task, state):
        _require(task["id"] not in ids, "III: duplicate task id")
        ids.add(task["id"])
        _require(task["family"] == public["family"], "III: mixed families")
        version, scope = task["version"], task["scope"]
        _require(type(version) is int and version > 0, "III: bad version")
        _require(bits.setdefault((scope, version), state["bit"]) == state["bit"],
                 "III: bit changed without revision")
        _iii(task, state)

    for step, (task, state) in enumerate(zip(tasks, private["tasks"]), 1):
        inspect(task, state)
        scope, v, event = task["scope"], task["version"], task["event"]
        events[event] = events.get(event, 0) + 1
        if scope in blocked:
            _require(event in ("blocked", "reopen"), "III: premature reuse")
        else:
            _require(event not in ("blocked", "reopen"), "III: orphan block/reopen")
        previous = versions.get(scope)
        if event in ("rotate", "reopen"):
            _require(previous is not None and v > previous, "III: revision not advanced")
        elif previous is not None:
            _require(previous == v, "III: unexplained revision")
        versions[scope] = v
        if event in ("conflict", "false"):
            blocked.add(scope)
        elif event == "reopen":
            blocked.remove(scope)
        source = task["source"]
        _require(sources.setdefault(scope, source) == source, "III: changed transfer source")
        if step <= 416:
            _require(source is None, "III: premature transfer")
        else:
            block = (step - 417) // 32
            _require(task["domain"] == "kit" and source in versions and sources[source] is None
                     and blocks.setdefault(scope, block) == block, "III: mixed transfer blocks")
            if block < 2:
                baseline = bits[source, versions[source]]
                _require(state["bit"] == (baseline ^ block), "III: transfer mismatch")
        if str(step) in checkpoints:
            copies, hidden = public["snapshots"][str(step)], private["snapshots"][str(step)]
            _require(len(copies) == len(hidden) == 8, "III: missing snapshot tasks")
            for index, (copy, snapshot) in enumerate(zip(copies, hidden)):
                scope = copy["scope"]
                _require(versions.get(scope) == copy["version"] and scope not in blocked
                         and copy["source"] is None and copy["event"] == "normal",
                         "III: unavailable snapshot")
                _require(index >= 2 or scope == tasks[index]["scope"], "III: anchor lost")
                inspect(copy, snapshot)
    _require(all(t["scope"] != tasks[0]["scope"] for t in tasks[1:]), "III: anchor repeated")
    return {"valid": True, "events": events, "tasks": len(tasks), "snapshots": len(checkpoints)}


def _initial(initial):
    _require(len(initial) == 2, "IV: need two areas")
    for area in initial:
        for field in ("weights", "methods", "costs", "durations"):
            values = area[field]
            _require(len(values) == 3 and all(type(x) is int for x in values),
                     "IV: wrong initial vector")
        _require(sorted(area["methods"]) == [0, 1, 2] and sorted(area["costs"]) == [1, 2, 3]
                 and sum(area["weights"]) == 100 and min(area["weights"]) > 0
                 and min(area["durations"]) > 0, "IV: invalid initial conditions")


def audit_iv(public, private):
    keys = {format(i, "03b") for i in range(8)}
    cases, latent = public["scenarios"], private["scenarios"]
    _require(public["direction"] == "IV" and cases.keys() == latent.keys() == keys,
             "IV: missing scenario")
    s, shifts = private["s"], private["shifts"]
    _require(type(s) is int and 49 <= s <= 65 and
             all(type(shifts[k]) is int and shifts[k] in (1, 2)
                 for k in ("rule", "frequency", "price")), "IV: invalid switch")
    _initial(private["initial"])
    denominators, audits = {}, {}
    for key in sorted(keys):
        tasks, states = cases[key], latent[key]
        _require(len({t["id"] for t in tasks}) == len(tasks) == len(states) == 128,
                 "IV: missing or repeated task")
        counts = [0, 0]
        denominators[key] = audits[key] = 0
        for i, (task, state) in enumerate(zip(tasks, states)):
            area, draw = task["area"], state["draw"]
            _require(type(area) is int and area in (0, 1) and type(draw) is int
                     and 0 <= draw < 100 and area == cases["000"][i]["area"]
                     and draw == latent["000"][i]["draw"], "IV: unpaired assignment")
            counts[area] += 1
            _require(task["audit"] is (counts[area] % 4 == 0), "IV: wrong audit schedule")
            audits[key] += int(task["audit"])
            if area == 0 and s <= i + 1 < s + 64:
                denominators[key] += 1
            # Независимо адресуем исходную таблицу, не переставляем её на месте.
            initial = private["initial"][area]
            flags = key if area == 0 and i + 1 >= s else "000"
            rule, freq, price = (int(flag) * shifts[k] for flag, k in
                                 zip(flags, ("rule", "frequency", "price")))
            weights = [initial["weights"][(j + freq) % 3] for j in range(3)]
            cause = sum(boundary <= draw for boundary in accumulate(weights))
            method = initial["methods"][(cause + rule) % 3]
            _require(_iv(task, state) == method and state["cause"] == cause,
                     "IV: cause or method mismatch")
            for field in ("costs", "durations"):
                _require(task[field] == [initial[field][(j + price) % 3] for j in range(3)],
                         f"IV: inconsistent {field}")
        _require(denominators[key] > 0, "IV: empty evaluation window")
    return {"valid": True, "denominators": denominators, "audits": audits}
