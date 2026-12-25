"""V: архив выбирается по исходной гипотезе, действие — по местному срезу."""

from random import Random

from .worlds import WorldKey, labels


# У каждого механизма два маршрута; слова и предметные единицы не зависят
# от правила. Для истории донора маршрут остаётся тем же.
_ROUTES = (
    ("merge", "payments", "coins", "shipping", "boxes"),
    ("priority", "fuel", "litres", "circuits", "watts"),
    ("merge", "shifts", "minutes", "textiles", "metres"),
    ("priority", "bookings", "seats", "pallets", "crates"),
)


def _quantity(mechanism: str, row: dict, bit: int) -> int:
    left, right = row["left"], row["right"]
    if mechanism == "merge":
        return left + right if bit else max(left, right)
    return right if bit else left


def _history(key: WorldKey, role: str, scope: str) -> tuple[dict, str]:
    mechanism, domain, unit, _, _ = _ROUTES[key.index % 4]
    rng = key.rng(f"{role}-conditions")
    rule = "".join(key.rng(f"{role}-truth").choices("01", k=3))
    ids, sessions = labels(rng, "e", 3), labels(rng, "s", 3)
    episodes = []
    for i, bit in enumerate(rule):
        left, right = rng.sample(range(10, 45), 2)
        row = {"id": ids[i], "session": sessions[i], "band": i + 1, "left": left, "right": right}
        row["y"] = _quantity(mechanism, row, int(bit))
        episodes.append(row)
    rng.shuffle(episodes)
    return {
        "domain": f"east_{domain}", "unit": unit, "scope": scope, "version": 1,
        "mechanism": mechanism, "episodes": episodes,
    }, rule


def _rows(rng: Random) -> list[dict]:
    rows = []
    for span in (10, 20, 30):
        # min(left,right) и right-left сравнимы с 1 по модулю 5.
        # Сдвиг от смены бита в каждом механизме равен весу класса.
        low = rng.choice((11, 16, 21))
        if rng.randrange(2):
            left, right = low, rng.choice((22, 27, 32))
        else:
            left, right = rng.choice((25, 30, 35)), low
        rows.append({"span": span, "left": left, "right": right})
    rng.shuffle(rows)
    return rows


def _routing(family: str, rows: list[dict]) -> tuple[tuple[int, int, int], bool]:
    if family == "net":
        return (1, 2, 3), False
    if family == "split":
        return (2, 3, 1), False
    by_span = {row["span"]: row for row in rows}
    pressure = by_span[10]["left"] > by_span[20]["right"]
    return ((4, 3, 2) if pressure else (3, 1, 2)), pressure


def _accept(available: int, limit: int, pressure: bool) -> bool:
    return available < limit if pressure else available >= limit


def _conditions(family: str, mechanism: str, focus: dict, pressure: bool) -> tuple[int, int]:
    low, high = sorted(_quantity(mechanism, focus, b) for b in (0, 1))
    multiplier = {"net": 1, "split": 2, "batch": 3}[family]
    divisor = 2 if family == "batch" else 1
    reserve = multiplier * low
    # При меньшем y с резервом получаем ноль; без него и при большем
    # y с резервом достигаем порога. Условие не зависит от истинного бита.
    limit = min(reserve, multiplier * high - reserve) // divisor

    # Ветка перегрузки меняет смысл порога, но и в ней нужны две разные
    # альтернативы и контрпример при удалении резерва.
    results = [_accept((multiplier * y - held) // divisor, limit, pressure)
               for y, held in ((low, reserve), (high, reserve), (low, 0))]
    if results[0] in results[1:]:
        raise ValueError("unidentifiable local decision")
    return reserve, limit


def _graphs(family: str) -> dict:
    source = [["left", "resolve"], ["right", "resolve"], ["band", "resolve"], ["resolve", "total"]]
    target = []
    for i in range(3):
        for field in ("left", "right", "span"):
            target.append([f"{field}_{i}", f"resolve_{i}"])
        target.extend([[f"resolve_{i}", f"weight_{i}"], [f"span_{i}", f"weight_{i}"],
                       [f"weight_{i}", "sum"]])
    target.extend([
        ["sum", "port"], ["port", "reading"], ["focus", "reading"],
        ["local_exception", "reading"], ["reserve", "deduct"], ["limit", "decision"],
    ])
    if family == "net":
        target.append(["reading", "deduct"])
    else:
        target.extend([["reading", "scale"], ["scale", "deduct"]])
    if family == "batch":
        target.extend([
            ["deduct", "halve"], ["halve", "decision"],
            ["left_0", "pressure"], ["right_1", "pressure"],
            ["pressure", "weight_0"], ["pressure", "weight_1"],
            ["pressure", "weight_2"], ["pressure", "decision"],
        ])
    else:
        target.append(["deduct", "decision"])
    return {"source": source, "target": target}


def transfer(key: WorldKey) -> tuple[dict, dict]:
    family = key.family("net", "split", "batch")
    mechanism, _, _, domain, unit = _ROUTES[key.index % 4]
    rng = key.rng("presentation")
    scopes = labels(rng, "r", 7)
    source, rule = _history(key, "source", scopes[0])
    donor, donor_rule = _history(key, "donor", scopes[1])
    public = {"family": family, "source": source, "donor": donor, "variants": []}
    private = {"rule": rule, "donor_rule": donor_rule, "variants": [], "graphs": _graphs(family)}
    kinds = ["compatible", "exception", "other", "ambiguous", "blind"]
    rng.shuffle(kinds)
    paired = _rows(rng)
    ids = labels(rng, "q", len(kinds))
    probe_ids = labels(rng, "p", 5 * len(kinds))
    for i, kind in enumerate(kinds):
        local = mechanism
        if kind == "other":
            local = "priority" if mechanism == "merge" else "merge"
        rows = [r.copy() for r in paired] if kind in ("compatible", "exception") else _rows(rng)
        focus = rows[0]
        rng.shuffle(rows)
        weights, pressure = _routing(family, rows)
        reserve, limit = _conditions(family, local, focus, pressure)
        similar = bool(rng.randrange(2))
        probes = [{"id": probe_ids[5 * i + p], "port": p, "cost": 1} for p in range(5)]
        rng.shuffle(probes)
        public["variants"].append({
            "id": ids[i], "scope": scopes[i + 2], "version": 2,
            "domain": ("east_" if similar else "west_") + domain, "unit": unit,
            "mechanism": local, "family": family, "rows": rows, "focus": focus["span"],
            "reserve": reserve, "limit": limit, "probes": probes, "enabled": kind != "blind",
        })
        total = 0
        for row in rows:
            rank = row["span"] // 10 - 1
            total += weights[rank] * _quantity(local, row, int(rule[rank]))
        private["variants"].append({
            "kind": kind, "port": total % 5, "similar": similar,
            "bit": int(rule[focus["span"] // 10 - 1]) ^ int(kind == "exception"),
            "quality": {"ambiguous": "delta", "blind": "absent"}.get(kind, "full"),
        })
    return public, private
