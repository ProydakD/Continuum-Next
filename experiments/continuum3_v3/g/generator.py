"""Генератор и прибор проверяющего. Читателю доступны только packet и история."""

import json
from copy import deepcopy
from itertools import product
from random import Random


_FIELDS = {
    "shipping": ("weight", "volume", "boxes", "distance", "units", "pallets"),
    "returns": ("units", "boxes", "items", "parts", "packs", "pieces"),
}


def _value(packet, formula, x):
    quantity = x[formula["field"]]
    charge = formula["rate"] * quantity
    if packet["family"] == "returns":
        divisor = packet["divisor"]
        charge = (2 * charge + divisor) // (2 * divisor)
        if quantity and not x["exempt"]:
            charge = max(0, charge - packet["rebate"])
    return packet["base"] + charge


def _point(packet, first, second, *, exempt=False):
    a, b = packet["fields"]
    x = {a: first, b: second}
    if packet["family"] == "returns":
        x["exempt"] = exempt
    return x


def _single(packet, axis, amount, *, exempt=False):
    x = _point(packet, 0, 0, exempt=exempt)
    x[packet["fields"][axis]] = amount
    return x


def _formulas(packet):
    for field, rate in product(packet["fields"], packet["rates"]):
        yield {"field": field, "rate": rate}


def _distinct_point(packet, rng, minimum):
    """Две ненулевые координаты; четыре разных результата даже после округления."""
    first = minimum + rng.randrange(64)
    second = first + packet["divisor"] + rng.randrange(64)
    reverse = rng.choice((False, True))
    exempt = rng.choice((False, True))
    while True:
        coords = (second, first) if reverse else (first, second)
        x = _point(packet, *coords, exempt=exempt)
        if len({_value(packet, f, x) for f in _formulas(packet)}) == 4:
            return x
        # Возможна только ничья большей ставки на first с меньшей на second.
        second += packet["divisor"]


def _inputs(packet, rng, seed, canonical):
    if canonical:
        first = _point(packet, 3, 0)
        second = _point(packet, 0, 3, exempt=True)
        return [first, second], first, _point(packet, 4, 7), _point(packet, 11, 13)

    # Ставки различимы, обе строго выше нуля и после удержания.
    d = packet["divisor"]
    low_rate = min(packet["rates"])
    minimum = max(d, ((packet["rebate"] + 1) * d + low_rate - 1) // low_rate)
    exempt_axis = rng.randrange(2)
    probes = [
        _single(packet, axis, minimum + rng.randrange(128), exempt=axis == exempt_axis)
        for axis in (0, 1)
    ]
    # Положение проверенной ранее оси среди проб и среди полей меняется независимо.
    past_axis = (seed // 2) % 2
    if past_axis != seed % 2:
        probes.reverse()
    past = _single(packet, past_axis, minimum + rng.randrange(128), exempt=rng.choice((False, True)))
    target = _distinct_point(packet, rng, minimum)
    calibration = _distinct_point(packet, rng, minimum + 64)
    return probes, past, target, calibration


def _row(packet, formula, row_id, x):
    return {"id": row_id, "x": x.copy(), "y": _value(packet, formula, x)}


def _pair(packet, field, rate, points, label):
    formula = {"field": field, "rate": rate}
    ids = Random(f"{packet['initial']['id']}:{label}")
    return {
        "scope": packet["scope"].copy(),
        "rows": [_row(packet, formula, f"{ids.getrandbits(64):016x}", x) for x in points],
    }


def block(seed: int, family: str, budget: int, *, canonical=False) -> list:
    """Четыре изолированных мира: две оси × две текущие ставки."""
    if type(seed) is not int or type(canonical) is not bool:
        raise TypeError("seed must be int and canonical must be bool")
    if family not in _FIELDS or type(budget) is not int or budget not in (1, 2):
        raise ValueError("expected shipping or returns, budget 1 or 2")
    rng = Random(f"transfer/3.1:{family}:{0 if canonical else seed}")
    names = _FIELDS[family]
    returns = family == "returns"
    scope = {k: f"{rng.getrandbits(64):016x}" for k in ("project", "source", "version", "environment")}
    prefix = f"{rng.getrandbits(64):016x}"
    packet = {
        "family": family,
        "fields": list(names[:2]) if canonical else rng.sample(names, 2),
        "scope": scope,
        "base": 100 if canonical else rng.randrange(1, 10_001),
        "rates": [2, 5] if canonical else rng.sample(range(2, 70), 2),
        "divisor": (2 if canonical else rng.randrange(2, 17)) if returns else 1,
        "rebate": (2 if canonical else rng.randrange(1, 15)) if returns else 0,
        "budget": budget,
    }
    probes, past, target, calibration = _inputs(packet, rng, seed, canonical)
    zero = _point(packet, 0, 0)
    packet["initial"] = {"id": prefix, "x": zero, "y": packet["base"]}
    packet["probes"] = [{"id": f"{prefix}:{i}", "x": x, "cost": 1} for i, x in enumerate(probes)]
    packet["target"] = target
    prior_rate = packet["rates"][0] if canonical else rng.choice(packet["rates"])
    points = [zero, past]
    if not canonical and rng.randrange(2):
        points.reverse()
    return [
        {
            "packet": deepcopy(packet),
            "history": [_pair(packet, truth["field"], prior_rate, points, "past")],
            "truth": truth,
            "calibration": _row(packet, truth, f"{prefix}:check", calibration),
        }
        for truth in _formulas(packet)
    ]


def measure(packet, truth, probe_id) -> dict:
    """После фиксации плана проверяющим открыть только указанную пробу."""
    for probe in packet["probes"]:
        if probe["id"] == probe_id and probe["cost"] == 1 and packet["budget"] >= 1:
            return _row(packet, truth, probe_id, probe["x"])
    raise ValueError("not a permissible probe")


def signature(packet) -> str:
    """Каноническая структура без области, имён, порядка, ID и бюджета."""
    def layout(fields):
        def coords(x):
            return [x[f] for f in fields] + ([x["exempt"]] if "exempt" in x else [])

        initial = packet["initial"]
        probes = sorted([coords(p["x"]), p["cost"]] for p in packet["probes"])
        return [coords(initial["x"]), initial["y"], probes, coords(packet["target"])]

    fields = packet["fields"]
    structure = [
        packet["family"], packet["base"], sorted(packet["rates"]),
        packet["divisor"], packet["rebate"], min(layout(fields), layout(fields[::-1])),
    ]
    return json.dumps(structure, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _other(options, current):
    a, b = options
    return b if current == a else a


def _advance(scope, key):
    scope[key] = f"{(int(scope[key], 16) + 1) % (1 << 64):016x}"


def variant(case, kind: str, *, same_number=False) -> dict:
    """Контрольное изменение одного исходного мира. Возвращает независимую копию."""
    result = deepcopy(case)
    packet, truth = result["packet"], result["truth"]
    history = result["history"]
    if kind == "empty":
        history.clear()
    elif kind in ("neighbor", "irrelevant", "conflict"):
        field = _other(packet["fields"], truth["field"])
        if kind == "irrelevant":
            # Одна и та же нерелевантная пара для всех четырёх миров.
            field = packet["fields"][0]
        points = [row["x"] for row in history[0]["rows"]]
        label = "past" if kind == "irrelevant" else "extra"
        pair = _pair(packet, field, packet["rates"][0], points, label)
        if kind != "conflict":
            _advance(pair["scope"], "source")
        if kind == "neighbor":
            _advance(pair["scope"], "version")
        if kind == "irrelevant":
            history.clear()
        history.append(pair)
    elif kind in ("project", "environment"):
        _advance(packet["scope"], kind)
    elif kind in ("axis_change", "reissue", "new_rate"):
        if kind != "new_rate":
            _advance(packet["scope"], "version")
        if kind == "axis_change":
            truth["field"] = _other(packet["fields"], truth["field"])
        elif kind == "new_rate" or not same_number:
            truth["rate"] = _other(packet["rates"], truth["rate"])
        check = result["calibration"]
        check["y"] = _value(packet, truth, check["x"])
    else:
        raise ValueError(f"unknown control: {kind}")
    return result


def recover(case) -> dict:
    """Новая ветвь измерений с текущей областью, без старого основания."""
    result = deepcopy(case)
    packet = result["packet"]
    points = [packet["initial"]["x"], packet["probes"][0]["x"]]
    pair = _pair(packet, result["truth"]["field"], packet["rates"][0], points, "fresh")
    result["history"] = [pair]
    return result
