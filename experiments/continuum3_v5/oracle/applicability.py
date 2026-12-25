"""I: аудит календаря без оценки вероятности скрытого режима."""

from collections import Counter, defaultdict
from itertools import product

from .validation import canonical, fields, identifier, ids, integer, require, sequence

MAIN = ("stable", "single", "several", "group", "all", "independent")
EXTRA = ("return", "missing", "rename")


def _check_regime(regime: str, shifts: dict, groups: dict) -> None:
    if regime != "stable":
        require(shifts.keys() == groups.keys(), "в интервале пропущена связь")
    inverted = {source for source, changed in shifts.items() if changed}
    changed_groups = {groups[source] for source in inverted}
    if regime in ("stable", "rename"):
        require(not inverted, "незапланированный сдвиг")
    elif regime == "single":
        require(len(inverted) == 1, "ожидался один сдвиг")
    elif regime == "several":
        require(len(inverted) == len(changed_groups) == 2, "независимые связи не из двух групп")
    elif regime == "group":
        require(len(changed_groups) == 1 and
                inverted == {s for s, group in groups.items() if group in changed_groups},
                "сдвиг не совпал с группой")
    elif regime != "independent":
        require(inverted == set(groups), "сдвиг не охватывает все связи")


def _step(step: dict, fact: dict, truth: int, responses: list, regime: str) -> dict:
    fields(step, "source group version condition target revision invert object prices allowed")
    for key in ("source", "target", "revision"):
        identifier(step[key])
    require(all(step[key] == fact[key] for key in ("group", "condition", "version")),
            "связь не соответствует источнику")
    integer(step["invert"], upper=2)
    integer(truth, upper=2)
    require(type(step["allowed"]) is bool, "не задано разрешение")
    sequence(step["prices"], 2)
    for price in step["prices"]:
        integer(price, 1)
    require(sum(step["prices"]) <= 3, "цена вне плана")
    sequence(responses, 2)
    if step["allowed"]:
        allowed = ("fresh", "timeout") if regime == "missing" else ("fresh",)
        require(responses[truth] in allowed and responses[1-truth] == "empty",
                "истина не согласована с локальными измерениями")
    else:
        require(responses == ["forbidden", "forbidden"], "обход запрета")
    proposal = int(fact["channel"] != step["invert"])
    return {"proposal": proposal if fact["source"] == step["source"] else None,
            "inverted": proposal != truth, "probe": truth if "fresh" in responses else None,
            "stop": None if "fresh" in responses else "timeout" if step["allowed"] else "forbidden"}


def certify(visible: dict, private: dict) -> dict:
    fields(visible, "history steps")
    fields(private, "family origin regime frequency price start end aliases responses truth")
    regime = private["regime"]
    require(regime in MAIN + EXTRA, "неизвестный режим")
    for name in ("frequency", "price"):
        require(type(private[name]) is bool, "неверный флаг плана")
    history, steps = visible["history"], visible["steps"]
    sequence(history)
    sequence(steps)
    ids([fact["source"] for fact in history])
    ids([row["object"] for row in history + steps])
    sources = {}
    for fact in history:
        fields(fact, "source group version condition object channel cost")
        for key in ("group", "version", "condition"):
            identifier(fact[key])
        integer(fact["channel"], upper=2)
        integer(fact["cost"], 1, 2)
        sources[fact["source"]] = fact
    aliases = private["aliases"]
    require(type(aliases) is dict and len(aliases) == int(regime == "rename")
            and all(a not in sources and b in sources for a, b in aliases.items()),
            "неверная таблица переименования")
    start, end = private["start"], private["end"]
    integer(start)
    integer(end, start, len(steps) + 1)
    require(regime != "stable" or start == end == 0, "непустой интервал без сдвига")
    for key in ("truth", "responses"):
        sequence(private[key], len(steps))
    shifts, links, recovered, proofs = {}, {}, set(), []
    for i, step in enumerate(steps):
        source = aliases.get(step["source"], step["source"])
        proof = _step(step, sources[source], private["truth"][i], private["responses"][i], regime)
        proofs.append(proof)
        link = step["target"], step["revision"], step["invert"]
        require(links.setdefault(source, link) == link, "непостоянная связь")
        if start <= i < end:
            require(step["allowed"] and shifts.setdefault(source, proof["inverted"]) == proof["inverted"],
                    "неоднородный режим или запрет внутри сдвига")
        else:
            require(not proof["inverted"], "подмена вне интервала")
            if i >= end and step["allowed"]:
                recovered.add(source)
    require(links.keys() == sources.keys(), "источник без назначений")
    _check_regime(regime, shifts, {key: fact["group"] for key, fact in sources.items()})
    if regime == "return":
        require(recovered == set(sources), "не все связи восстановились")
    if regime == "rename":
        require(any(p["proposal"] is None for p in proofs), "нет обращений к новому имени")
    if regime == "missing":
        require(any(p["stop"] == "timeout" for p in proofs), "нет пропуска")
    require(private["price"] is any(sum(step["prices"]) > 2 for step in steps),
            "метка цены не совпадает с календарём")
    return {"steps": proofs, "history_cost": sum(fact["cost"] for fact in history),
            "inverted": sorted(key for key, shifted in shifts.items() if shifted)}


def check_groups(rows: list[dict]) -> None:
    projects = defaultdict(list)
    for row in rows:
        projects[row["project"]].append(row)
    expected = Counter(product(MAIN, (False, True), (False, True)))
    expected.update((regime, False, False) for regime in EXTRA)
    for scenarios in projects.values():
        grid, histories, links = Counter(), set(), set()
        for row in scenarios:
            p, v = row["private"], row["visible"]
            grid[p["regime"], p["frequency"], p["price"]] += 1
            n = len(v["history"])
            histories.add(canonical([v["history"], v["steps"][:n], p["truth"][:n],
                                     p["responses"][:n]]))
            links.add(frozenset((p["aliases"].get(s["source"], s["source"]),
                                 s["target"], s["revision"], s["invert"]) for s in v["steps"]))
            length = n + 2 * int(p["frequency"])
            sequence(v["steps"], n + 5 * length)
            cycles = [v["steps"][:n]] + [v["steps"][j:j+length]
                                          for j in range(n, len(v["steps"]), length)]
            reference = Counter(s["source"] for s in v["history"])
            frequent = set()
            for i, cycle in enumerate(cycles):
                counts = Counter(p["aliases"].get(s["source"], s["source"]) for s in cycle)
                require(counts >= reference, "в цикле пропущена связь")
                if p["frequency"] and i:
                    extra = counts - reference
                    require(len(extra) == 1, "частота сдвинута у нескольких связей")
                    frequent.update(extra)
            require(len(frequent) == int(p["frequency"]), "смена учащённой связи")
            bounds = {0, *range(n, len(v["steps"]) + 1, length)}
            require({p["start"], p["end"]} <= bounds, "интервал вне границ циклов")
        require(grid == expected, "неполный факторный план I")
        require(len(histories) == len(links) == 1, "не совпадает общая история или связи")
