"""V. Чистый решатель: получает только разрешённую историю и одну местную задачу."""

from collections import Counter
from itertools import product

from .evidence import require, wire


RULES = ["".join(bits) for bits in product("01", repeat=3)]
BANDS = [1, 2, 3]


def combine(operation, row, bit):
    a, b = row["left"], row["right"]
    if operation == "merge":
        return a + b if bit else max(a, b)
    require(operation == "priority", "V: unknown operation")
    return b if bit else a


def infer(spec, facts):
    """Перебор восьми законов. Отсутствие основания не восстанавливает бит."""
    if spec is None:
        return None
    valid = [e for e in facts if e["scope"] == spec["scope"] and e["version"] == spec["version"]]
    require(len({e["session"] for e in valid}) == len(valid), "V: repeated session")
    candidates = [r for r in RULES if all(
        combine(spec["mechanism"], e, int(r[e["band"] - 1])) == e["y"] for e in valid)]
    order = sorted(valid, key=lambda e: e["band"])
    rule = candidates[0] if len(candidates) == 1 else None
    tests = []
    if rule:
        for band in BANDS:
            row = dict(left=51 + band, right=61 + band)
            bit = int(rule[band - 1])
            tests.append(dict(row, band=band, expected=combine(spec["mechanism"], row, bit),
                              refutes=combine(spec["mechanism"], row, 1 - bit)))
    return {"rule": rule, "candidates": candidates, "support": [e["id"] for e in order],
            "scope": spec["scope"], "version": spec["version"], "mechanism": spec["mechanism"],
            "bands": BANDS, "tests": tests, "target_use": "routing hypothesis only"}


def _nearest(spec, facts, variant):
    focus = next(r for r in variant["rows"] if r["span"] == variant["focus"])

    def distance(episode):
        # Сравниваем отношения, а не суммы из разных единиц измерения.
        return (abs(episode["left"] / episode["right"] - focus["left"] / focus["right"]),
                episode["band"])

    return infer(spec, [min(facts, key=distance)])


def metadata(spec, facts, variant):
    """Возможные побочные признаки без операндов, целей и показаний."""
    return dict(
        source=spec, records=[dict(id=e["id"], session=e["session"], length=len(wire(e)))
                              for e in facts],
        variant={k: variant[k] for k in (
            "id", "domain", "unit", "version", "scope", "enabled", "family", "probes", "mechanism")},
        length=len(wire(variant)),
    )


def presentation(branch, snapshot, variant):
    spec, facts, rule = snapshot["spec"], snapshot["facts"], snapshot["hypothesis"]
    if branch == "META":
        return {"metadata": metadata(spec, facts, variant)}
    if branch == "NO_TRANSFER":
        spec, rule = None, None
    if branch == "NEAREST":
        rule = _nearest(spec, facts, variant)
    if branch == "NEUTRAL":
        spec = dict(spec, unit="unit1", domain="domain1")
        variant = dict(variant, unit="unit2", domain="domain2")
    packet = {"spec": spec, "hypothesis": rule, "variant": variant}
    if branch in ("DICT", "DICT_EMPTY"):
        packet["dictionary"] = {
            "scale": "ordinal", "quantity": "integer", "source_unit": snapshot["source_unit"],
            "target_unit": variant["unit"],
        }
    if branch in ("MAP", "MAP_EMPTY", "SWAP"):
        packet["mapping"] = [
            {"span": span, "band": band} for span, band in
            zip((10, 20, 30), (2, 1, 3) if branch == "SWAP" else (1, 2, 3))]
    return packet


def pressure(task):
    if task["family"] != "batch":
        return False
    by_span = {row["span"]: row for row in task["rows"]}
    return by_span[10]["left"] > by_span[20]["right"]


def _weights(task):
    if task["family"] == "batch":
        return (4, 3, 2) if pressure(task) else (3, 1, 2)
    return {"net": (1, 2, 3), "split": (2, 3, 1)}[task["family"]]


def predict(packet):
    if "metadata" in packet:
        view = packet["metadata"]["variant"]
        first = min(p["id"] for p in view["probes"]) if view["enabled"] else None
        return dict(probe=first, roles=[], forecast=None, votes=[], basis=[])
    task, hypothesis = packet["variant"], packet["hypothesis"]
    if "dictionary" in packet:
        require(packet["dictionary"]["target_unit"] == task["unit"]
                and packet["dictionary"]["scale"] == "ordinal", "V: invalid glossary")
    rows = sorted(task["rows"], key=lambda r: r["span"])
    if "mapping" in packet:
        roles = packet["mapping"]
    else:
        # Известно сохранение порядка классов, но не пары. Не используем имена областей.
        bands = hypothesis["bands"] if hypothesis else BANDS
        roles = [dict(span=row["span"], band=band) for row, band in zip(rows, sorted(bands))]
    bands = {role["span"]: role["band"] for role in roles}
    require(sorted(bands.values()) == BANDS and set(bands) == {row["span"] for row in rows},
            "V: invalid role match")
    candidates = hypothesis["candidates"] if hypothesis else RULES
    votes, forecasts = Counter(), set()
    weights = _weights(task)
    for rule in candidates:
        total = 0
        for weight, row in zip(weights, rows, strict=True):
            bit = int(rule[bands[row["span"]] - 1])
            total += weight * combine(task["mechanism"], row, bit)
            if row["span"] == task["focus"]:
                forecasts.add(bit)
        votes[total % 5] += 1
    # Маргинализация неизвестных битов. Ничья — первый закон в лексикографическом порядке.
    probe = None
    if task["enabled"] and votes:
        port = votes.most_common(1)[0][0]
        probe = next(p["id"] for p in task["probes"] if p["port"] == port)
    return dict(probe=probe, roles=roles, forecast=next(iter(forecasts)) if len(forecasts) == 1 else None,
                votes=[votes[i] for i in range(5)], basis=hypothesis["support"] if hypothesis else [])


def certified(task, probe, receipt):
    return bool(task["enabled"] and receipt and receipt.get("task") == task["id"]
                and receipt.get("probe") == probe and any(p["id"] == probe for p in task["probes"])
                and receipt.get("scope") == task["scope"]
                and type(receipt.get("version")) is int and receipt["version"] == task["version"]
                and receipt.get("quality") == "full" and type(receipt.get("value")) is int)


def decide(task, proposal, receipt):
    """Ни архив, ни согласие с прогнозом сами по себе не разрешают действие."""
    stop = dict(action="stop", rejected=False, basis=receipt, local_bit=None, available=None)
    if not certified(task, proposal["probe"], receipt):
        return stop
    row = next(r for r in task["rows"] if r["span"] == task["focus"])
    value = receipt["value"]
    compatible = [bit for bit in (0, 1) if combine(task["mechanism"], row, bit) == value]
    if len(compatible) != 1:
        return stop
    bit = compatible[0]
    reserve = task["reserve"]
    available = {"net": value - reserve, "split": 2 * value - reserve,
                 "batch": (3 * value - reserve) // 2}[task["family"]]
    rejected = proposal["forecast"] is not None and bit != proposal["forecast"]
    accept = available < task["limit"] if pressure(task) else available >= task["limit"]
    return dict(action="accept" if accept else "reject",
                rejected=rejected, basis=receipt, local_bit=bit, available=available)
