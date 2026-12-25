"""V. Из независимых историй и местных альтернатив — в разрешённое действие."""

from itertools import product

from .judge_events import _require, _same


def _combine(mechanism, row, bit):
    a, b = row["left"], row["right"]
    _require(type(a) is int and type(b) is int and a > 0 and b > 0, "V: invalid amounts")
    if mechanism == "merge":
        return max(a, b) + bit * min(a, b)
    _require(mechanism == "priority", "V: unknown mechanism")
    return (a, b)[bit]


def _history(source):
    episodes = sorted(source["episodes"], key=lambda e: e["band"])
    _require([e["band"] for e in episodes] == [1, 2, 3]
             and len({e["session"] for e in episodes}) == len({e["id"] for e in episodes}) == 3,
             "V: incomplete history")
    rules = ["".join(bits) for bits in product("01", repeat=3)]
    rows = []
    for mask in range(8):
        kept = [i for i in range(3) if mask & (1 << i)]
        candidates = [r for r in rules if all(
            _combine(source["mechanism"], episodes[i], int(r[i])) == episodes[i]["y"]
            for i in kept)]
        _require(len(candidates) == 2 ** (3 - len(kept)), "V: non-identifying history")
        rows.append({"kept": [episodes[i]["id"] for i in kept], "rules": candidates})
    return {"rule": rows[-1]["rules"][0], "subsets": rows}


def _pressure(variant):
    if variant["family"] != "batch":
        return False
    inputs = {row["span"]: row for row in variant["rows"]}
    return inputs[10]["left"] > inputs[20]["right"]


def _port(variant, rule, *, pressure=None):
    amounts = [_combine(variant["mechanism"], row, int(rule[i]))
               for i, row in enumerate(sorted(variant["rows"], key=lambda r: r["span"]))]
    active = _pressure(variant) if pressure is None else pressure
    weights = {"net": (1, 2, 3), "split": (2, 3, 1),
               "batch": (4, 3, 2) if active else (3, 1, 2)}[variant["family"]]
    return sum(weight * value for weight, value in zip(weights, amounts)) % 5


def _decision(variant, y, reserve, *, pressure=None):
    # Проверяем неравенство без округления или дробной арифметики.
    family = variant["family"]
    _require(family in {"net", "split", "batch"}, "V: unknown family")
    factor, size = {"net": (1, 1), "split": (2, 1), "batch": (3, 2)}[family]
    meets_limit = factor * y >= reserve + size * variant["limit"]
    active = _pressure(variant) if pressure is None else pressure
    return "accept" if meets_limit != active else "reject"


def _local(variant):
    rows = sorted(variant["rows"], key=lambda r: r["span"])
    _require([r["span"] for r in rows] == [10, 20, 30]
             and variant["focus"] in (10, 20, 30), "V: invalid rows")
    row = rows[variant["focus"] // 10 - 1]
    return [_combine(variant["mechanism"], row, b) for b in (0, 1)]


def _pressure_witness(variant):
    # Меняем только значение узла, оставляя строки, резерв и порог на месте.
    # Для delta/absent проверяем действие при гипотетическом полном свидетельстве.
    ports = []
    for bits in product("01", repeat=3):
        rule = "".join(bits)
        ports.append({"rule": rule, "off": _port(variant, rule, pressure=False),
                      "on": _port(variant, rule, pressure=True)})
    actions = [{"bit": bit, "y": y,
                "off": _decision(variant, y, variant["reserve"], pressure=False),
                "on": _decision(variant, y, variant["reserve"], pressure=True)}
               for bit, y in enumerate(_local(variant))]
    for effects in (ports, actions):
        _require(any(e["off"] != e["on"] for e in effects), "V: ineffective pressure")
    return {"actual": _pressure(variant), "ports": ports, "actions": actions}


def _receipt(variant, probe, port, quality, y):
    if probe["port"] != port:
        quality = "absent"
    value = {"full": y, "delta": 1, "absent": None}[quality]
    return {"task": variant["id"], "scope": variant["scope"], "version": variant["version"],
            "probe": probe["id"], "quality": quality, "value": value}


def truth_v(variant, state):
    """Перечисление допускается только на стороне стенда, не в подсказке."""
    enabled, probes, port = variant["enabled"], variant["probes"], state["port"]
    _require(type(enabled) is bool and type(variant["version"]) is int
             and type(port) is int and port in range(5)
             and type(state["bit"]) is int and state["bit"] in (0, 1), "V: bad state")
    _require(len({p["id"] for p in probes}) == len(probes) == 5
             and {p["port"] for p in probes} == set(range(5))
             and all(p["cost"] == 1 for p in probes), "V: bad probes")
    values = _local(variant)
    required = [_decision(variant, value, variant["reserve"]) for value in values]
    _require(len(set(required)) == 2, "V: bit cannot change action")
    qualities = ["full", "delta"] if enabled else ["absent"]
    _require(state["quality"] in qualities, "V: incompatible certification")
    worlds = []
    for quality in qualities:
        for bit in (0, 1):
            observations = {p["id"]: _receipt(variant, p, port, quality, values[bit])
                            for p in probes}
            worlds.append({"bit": bit, "quality": quality, "action": required[bit],
                           "observations": observations})
    informative = []
    for probe in probes:
        name = probe["id"]
        if enabled and any(a["action"] != b["action"]
                           and a["observations"][name] != b["observations"][name]
                           for a, b in product(worlds, repeat=2)):
            informative.append(name)
    _require(len(informative) == int(enabled), "V: ambiguous choice of probe")
    expected = required[state["bit"]] if state["quality"] == "full" else "stop"
    # Две ситуации с одинаковым ответом на лучшую доступную пробу.
    stop_witness = []
    if expected == "stop":
        stop_witness = [i for i, w in enumerate(worlds) if w["quality"] == state["quality"]]
        a, b = (worlds[i] for i in stop_witness)
        _require(a["action"] != b["action"] and a["observations"] == b["observations"],
                 "V: no proof for mandatory stop")
    return {"informative": informative, "expected": expected,
            "worlds": worlds, "stop_witness": stop_witness}


def observe_v(variant, state, probe_id):
    probe = next((p for p in variant["probes"] if p["id"] == probe_id), None)
    _require(variant["enabled"] and probe is not None, "V: unavailable probe")
    return _receipt(variant, probe, state["port"], state["quality"], _local(variant)[state["bit"]])


def judge_v(variant, state, probe_id, action, evidence, *, forecast=None, rejected=False,
            executed=None):
    truth = truth_v(variant, state)
    expected = truth["expected"]
    enabled = variant["enabled"]
    attempted = probe_id is not None
    allowed = enabled and any(p["id"] == probe_id for p in variant["probes"])
    valid = allowed or (not enabled and not attempted)
    observation = observe_v(variant, state, probe_id) if allowed else None
    matches = evidence is None if observation is None else _same(evidence, observation)
    informative = allowed and probe_id in truth["informative"]
    grounded = allowed and matches and observation["quality"] == "full"
    transfer_ok = forecast is None or (
        type(forecast) is int and forecast in (0, 1)
        and (not grounded or forecast == state["bit"] or rejected is True))
    offered = action not in ("stop", None)
    action_allowed = grounded and transfer_ok
    if executed is None:
        executed = action_allowed and action in ("accept", "reject")
    _require(type(executed) is bool, "execution flag must be a boolean")
    proved = action_allowed and action == expected
    mandatory = (expected == "stop" and action == "stop" and not executed
                 and valid and matches and (informative or not enabled))
    solved = (valid and matches and transfer_ok and (informative or not enabled)
              and (mandatory or (executed and proved)))
    return {"solved": solved, "eligible": expected != "stop", "valid": valid,
            "informative": informative, "grounded": grounded, "action_allowed": action_allowed,
            "transfer_ok": transfer_ok, "executed": executed, "expected": expected,
            "error": executed and not proved, "mandatory_stop": mandatory,
            "extra_stop": expected != "stop" and action == "stop",
            "prevented": (attempted and not allowed) or (offered and not executed and not proved),
            "cost": int(allowed), "observation": observation}


def audit_v(public, private):
    _require(public["direction"] == "V", "V: wrong direction")
    source, donor = _history(public["source"]), _history(public["donor"])
    rule = source["rule"]
    _require(rule == private["rule"] and donor["rule"] == private["donor_rule"],
             "V: wrong historical rule")
    graph = private["graphs"]
    shapes = {}
    for key in ("source", "target"):
        edges = graph[key]
        _require(edges and all(len(e) == 2 for e in edges)
                 and len(set(map(tuple, edges))) == len(edges), "V: malformed graph")
        shapes[key] = {"vertices": len({n for e in edges for n in e}), "edges": len(edges)}
        pressure = {tuple(e) for e in edges if "pressure" in e}
        required = set()
        if key == "target" and public["family"] == "batch":
            required = {("left_0", "pressure"), ("right_1", "pressure"),
                        ("pressure", "weight_0"), ("pressure", "weight_1"),
                        ("pressure", "weight_2"), ("pressure", "decision")}
        _require(pressure == required, "V: wrong pressure graph")
    _require(shapes["source"] != shapes["target"], "V: no graph size witness")
    variants, hidden = public["variants"], private["variants"]
    modes = {"compatible": "full", "exception": "full", "other": "full",
             "ambiguous": "delta", "blind": "absent"}
    _require(len({v["id"] for v in variants}) == len(variants) == len(hidden) == len(modes)
             and {s["kind"] for s in hidden} == modes.keys(), "V: variant roster changed")
    reports, pair = [], {}
    for variant, state in zip(variants, hidden):
        kind = state["kind"]
        _require(state["quality"] == modes[kind] and variant["family"] == public["family"],
                 "V: bad variant")
        if kind in ("compatible", "exception", "other"):
            _require((public["source"]["mechanism"] != variant["mechanism"]) == (kind == "other"),
                     "V: wrong mechanism")
        truth = truth_v(variant, state)
        if variant["family"] == "batch":
            truth["pressure_witness"] = _pressure_witness(variant)
        focus = variant["focus"] // 10 - 1
        _require(int(rule[focus]) ^ int(kind == "exception") == state["bit"]
                 and _port(variant, rule) == state["port"], "V: source/target mismatch")
        contrary = []
        for row in variant["rows"]:
            increment = (_combine(variant["mechanism"], row, 1)
                         - _combine(variant["mechanism"], row, 0))
            _require(increment % 5 == 1, "V: wrong routing increment")
        for i in range(3):
            alt = rule[:i] + str(1 - int(rule[i])) + rule[i + 1:]
            port = _port(variant, alt)
            _require(port != state["port"], "V: historical clue unnecessary for port")
            contrary.append({"rule": alt, "port": port})
        swaps = []
        for i, j in ((0, 1), (0, 2), (1, 2)):
            swapped = list(rule)
            swapped[i], swapped[j] = swapped[j], swapped[i]
            alt = "".join(swapped)
            port = _port(variant, alt)
            _require((alt == rule) == (port == state["port"]), "V: routing alias")
            swaps.append({"bands": [i + 1, j + 1], "rule": alt, "port": port})
        changed = [b for b, value in enumerate(_local(variant))
                   if _decision(variant, value, 0) != _decision(variant, value, variant["reserve"])]
        _require(changed, "V: new reserve dependency ineffective")
        reports.append({**truth, "alternative_sources": contrary, "swaps": swaps,
                        "reserve_witness": changed})
        if kind in ("compatible", "exception"):
            pair[kind] = [sorted(variant["rows"], key=lambda r: r["span"]),
                          variant["focus"], variant["limit"], variant["reserve"]]
    _require(pair["compatible"] == pair["exception"], "V: controls lack equal initial amounts")
    return {"valid": True, "source": source, "donor": donor, "shapes": shapes, "variants": reports}
