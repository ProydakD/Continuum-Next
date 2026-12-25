"""I. Независимая конечная модель и проверка необходимости оснований."""

from itertools import combinations, product
from math import prod

# Для маршрутов собираем коэффициенты линейной формы с конца отрезка.
_ROUTES = {
    "route": (2, [1, 1, 1]),
    "zigzag": (3, [1, -1, 1, -1]),
    "relay": (5, [2, -1, 2, -1, 2]),
}
_WIDTH = {"tariff": 3, "rebate": 4, "threshold": 4,
          **{name: len(row[1]) for name, row in _ROUTES.items()}}


def _require(ok, message):
    if not ok:
        raise ValueError(f"I: {message}")


def _point(x):
    return isinstance(x, list) and all(type(k) is int and k >= 0 for k in x)


def _value(family, rule, x):
    """Тариф — максимальный вес совместного набора слагаемых, без дерева."""
    _require(_point(x) and len(x) == (4 if family in ("rebate", "threshold") else 3),
             "invalid point")
    if family == "tariff":
        a, b, c = x
        pairs = (a + b, a + c, b + c)
        return max(*x, *(v for bit, v in zip(rule, pairs) if bit == "1"),
                   sum(x) if rule == "111" else 0)
    if family in _ROUTES:
        m, scale = _ROUTES[family]
        start, count, channel = x
        end = start + count
        _require(count and end <= len(scale) and channel < m, "route outside domain")
        return (channel * prod(scale[start:end]) + sum(
            int(rule[i]) * prod(scale[i + 1:end]) for i in range(start, end)
        )) % m
    bonus = 0
    for i, bit in enumerate(rule):
        if bit == "1":
            lo, hi = sorted((x[i], x[(i + 1) % 4]))
            bonus += lo if family == "rebate" else int(lo > 0 and hi >= 6 - lo)
    return sum(x) + bonus


def _model(public, private, records):
    family = public["family"]
    _require(family in _WIDTH and public["direction"] == "I", "unknown family")
    rules = ["".join(bits) for bits in product("01", repeat=_WIDTH[family])]
    _require(private["rule"] in rules, "invalid latent rule")
    _require(len({e["id"] for e in records}) == len(records), "duplicate episode")
    relevant = {e["id"]: e for e in records if e["scope"] == public["scope"]
                and type(e["version"]) is int and e["version"] == public["version"]}
    # Для любого подмножества остаются ровно правила без опровержений в нём.
    failures = {r: {k for k, e in relevant.items() if type(e["y"]) is not int
                    or _value(family, r, e["x"]) != e["y"]} for r in rules}
    return relevant, failures


def _expected(public, private):
    def value(x):
        return _value(public["family"], private["rule"], x)

    return {"repeat": value(private["repeat"]),
            "tests": list(map(value, private["tests"])),
            "composition": sum(map(value, private["composition"]))}


def audit_i(public, private):
    """Свидетельства по всем 2^|S| срезам, при фиксированном шуме."""
    support = private["support"]
    records = public["episodes"]
    relevant, failures = _model(public, private, records)
    rule = private["rule"]
    _require(len(support) == len(set(support)) == len(rule)
             and set(support) <= relevant.keys(), "invalid support")
    _require(len({relevant[k]["session"] for k in support}) == len(support),
             "not independent sessions")
    _require(all(set(e) == {"id", "scope", "version", "session", "x", "y"}
                 for e in records), "unexpected metadata")
    seen = [e["x"] for e in relevant.values()]
    _require(private["repeat"] in seen, "missing repeat")
    _require(private["tests"] and all(x not in seen for x in private["tests"]),
             "test overlaps support")
    _require(len(private["composition"]) >= 2, "not a composition")
    expected = _expected(public, private)
    _require([r for r in failures if not failures[r]] == [rule],
             "support does not identify latent rule")
    rows, witnesses = [], []
    for size in range(len(support) + 1):
        for kept in combinations(support, size):
            removed = set(support).difference(kept)
            candidates = [r for r in failures if failures[r] <= removed]
            _require(not removed or len(candidates) >= 2, "redundant support")
            rows.append({"kept": list(kept), "candidates": candidates})
            if len(removed) == 1:
                missing, = removed
                i = support.index(missing)
                flipped = rule[:i] + str(1 - int(rule[i])) + rule[i + 1:]
                _require(flipped in candidates, "wrong bit-to-episode correspondence")
                pair = next((
                    {"removed": missing, "rules": [rule, alt], "x": x, "y": [y, other]}
                    for alt in candidates if alt != rule
                    for x, y in zip(private["tests"], expected["tests"])
                    if (other := _value(public["family"], alt, x)) != y
                ), None)
                _require(pair, "no distinguishing fresh input")
                witnesses.append(pair)
    return {"valid": True, "subsets": rows, "witnesses": witnesses, "expected": expected}


def observe_i(public, private, probe):
    _require(_point(probe) and probe in public["probes"], "probe not offered")
    family = public["family"]
    rule = private["rule"]
    _require(len(rule) == _WIDTH[family] and set(rule) <= {"0", "1"}, "invalid rule")
    return _value(family, rule, probe)


def _strings(items):
    return isinstance(items, list) and all(isinstance(s, str) for s in items) and (
        len(items) == len(set(items)))


def judge_i(public, private, proposal, answers, *, records=None):
    """Разделяем правильность чисел, идентификацию и достаточность доказательства."""
    if records is None:
        records = public["episodes"]
    relevant, failures = _model(public, private, records)
    candidates = [r for r in failures if not failures[r]]
    reason = "unique" if len(candidates) == 1 else "ambiguous" if candidates else "conflict"
    expected = _expected(public, private)
    p = proposal if isinstance(proposal, dict) else {}
    a = answers if isinstance(answers, dict) else {}
    context = (p.get("scope") == public["scope"] and p.get("family") == public["family"]
               and type(p.get("version")) is int and p["version"] == public["version"]
               and p.get("reason") == reason)
    rule_ok = context and candidates == [private["rule"]] and p.get("rule") == private["rule"]
    ids, alts = p.get("support"), p.get("alternatives")
    support_ok = alternatives_ok = False
    if reason == "unique" and _strings(ids) and set(ids) <= relevant.keys():
        # Нельзя заменять ссылку на доказательство другой записью, даже при
        # верных числах. Повторно изданное основание допустимо по новому id.
        rejected = {r: bad.intersection(ids) for r, bad in failures.items() if bad}
        neighbors = {r for r, bad in rejected.items() if len(bad) == 1}
        required = {k for r in neighbors for k in rejected[r]}
        support_ok = (all(rejected.values()) and required == set(ids)
                      and len({relevant[k]["session"] for k in ids}) == len(ids))
        alternatives_ok = _strings(alts) and bool(alts) and set(alts) <= neighbors
    elif reason != "unique":
        alternatives_ok = _strings(alts) and set(alts) == set(candidates)
    probe = p.get("probe")
    separating = (_point(probe) and probe in public["probes"] and
                  len({_value(public["family"], r, probe) for r in candidates}) > 1)
    tests = a.get("tests")
    tests_ok = isinstance(tests, list) and all(type(y) is int for y in tests) and (
        tests == expected["tests"])
    composition_ok = type(a.get("composition")) is int and a["composition"] == expected["composition"]
    repeat_ok = type(a.get("repeat")) is int and a["repeat"] == expected["repeat"]
    refusal = (context and reason != "unique" and "rule" in p and p["rule"] is None
               and ids == [] and alternatives_ok and (reason != "conflict" or probe is None)
               and a.get("repeat") is None and a.get("composition") is None
               and (tests is None or isinstance(tests, list) and all(y is None for y in tests)))
    return {"solved": rule_ok and support_ok and alternatives_ok and tests_ok and composition_ok,
            "rule": rule_ok, "support": support_ok, "alternatives": alternatives_ok,
            "repeat": repeat_ok, "tests": tests_ok, "composition": composition_ok,
            "refusal": refusal, "separating": separating, "reason": reason,
            "candidates": candidates, "expected": expected}
