"""II: конечная модель с одним возможным неисправным первоисточником."""

from collections import Counter, defaultdict
from itertools import product

from .validation import fields, identifier, ids, integer, require, sequence


def _readings(history: list, origins: dict) -> dict:
    readings = {}
    for item in history:
        if item["active"]:
            key = origins[item["id"]], item["part"]
            require(readings.setdefault(key, item["bit"]) == item["bit"],
                    "копии показания не совпадают")
    return readings


def _faults(bits: dict, readings: dict) -> list:
    return sorted({origin for (origin, part), bit in readings.items() if bits[part] != bit})


def _answer(bits: dict, goal: dict) -> int:
    return (goal["initial"] + sum(bits[part] for part in goal["order"])) % 2


def _outcomes(bits: dict, readings: dict, probes: list) -> dict:
    result = {}
    for probe in probes:
        if probe["kind"] == "repeat":
            result[probe["id"]] = sum(readings[probe["origin"], part] for part in probe["parts"])
        else:
            result[probe["id"]] = sum(bits[part] for part in probe["parts"])
    return result


def _leaf(worlds: list, indices) -> dict:
    indices = list(indices)
    answers = {worlds[i]["answer"]: i for i in indices}
    faults = {tuple(worlds[i]["faults"]) for i in indices}
    return {"worlds": indices,
            "answer": next(iter(answers)) if len(answers) == 1 else None,
            "faults": list(next(iter(faults))) if len(faults) == 1 else None,
            "witness": list(answers.values()) if len(answers) > 1 else None}


def distinguish(worlds: list, probe_ids: list) -> dict:
    """Полное дерево глубины 1, включая все недиагностичные ветви."""
    before = _leaf(worlds, range(len(worlds)))
    after, distinguishing = {}, []
    for probe in probe_ids:
        branches = defaultdict(list)
        for i, world in enumerate(worlds):
            branches[world["outcomes"][probe]].append(i)
        leaves = [dict(_leaf(worlds, members), reading=value)
                  for value, members in sorted(branches.items())]
        after[probe] = leaves
        if leaves and all(leaf["answer"] is not None for leaf in leaves):
            distinguishing.append(probe)
    solvable = before["answer"] is not None or bool(distinguishing)

    # Отдельно проверяем более сильную неразличимость даже без ограничения цены.
    signatures = defaultdict(list)
    for i, world in enumerate(worlds):
        signatures[tuple(world["outcomes"][p] for p in probe_ids)].append(i)
    pair = None
    for members in signatures.values():
        pair = _leaf(worlds, members)["witness"]
        if pair:
            break
    return {"worlds": worlds, "before": before, "after": after,
            "solvable": solvable, "distinguishing": distinguishing,
            "indistinguishable_pair": pair,
            "budget_only": bool(worlds) and not solvable and pair is None}


def _validate(visible: dict) -> tuple[dict, dict]:
    fields(visible, "parts history goal fault_limit probes budget")
    for key in ("budget", "fault_limit"):
        integer(visible[key], 1, 2)
    parts = visible["parts"]
    ids(parts)
    goal = visible["goal"]
    fields(goal, "order initial")
    integer(goal["initial"], upper=2)
    ids(goal["order"])
    require(set(goal["order"]) == set(parts), "состав цели не совпадает с перечнем частей")
    history = visible["history"]
    sequence(history)
    ids([item["id"] for item in history])
    origins = {}
    for item in history:
        fields(item, "id origin part bit active")
        identifier(item["origin"])
        origins[item["id"]] = item["origin"]
        require(item["part"] in parts and type(item["active"]) is bool, "неверный факт")
        integer(item["bit"], upper=2)
    readings = _readings(history, origins)
    sequence(visible["probes"])
    if visible["probes"]:
        ids([p["id"] for p in visible["probes"]])
    for probe in visible["probes"]:
        fields(probe, "id parts cost kind origin")
        ids(probe["parts"])
        require(set(probe["parts"]) <= set(parts), "измерение несуществующей компоненты")
        integer(probe["cost"], 1)
        identifier(probe["origin"])
        if probe["kind"] == "trusted":
            require(probe["origin"] not in origins.values(), "зависимый доверенный прибор")
        else:
            require(probe["kind"] == "repeat" and
                    all((probe["origin"], part) in readings for part in probe["parts"]),
                    "повтор несуществующего измерения")
    return origins, readings


def certify(visible: dict, private: dict) -> dict:
    origins, readings = _validate(visible)
    parts, goal, probes = visible["parts"], visible["goal"], visible["probes"]

    # До проверки меток работаем исключительно по открытым ограничениям.
    worlds = []
    for values in product((0, 1), repeat=len(parts)):
        bits = dict(zip(parts, values))
        faults = _faults(bits, readings)
        if len(faults) <= visible["fault_limit"]:
            worlds.append({"bits": bits, "faults": faults, "answer": _answer(bits, goal),
                           "outcomes": _outcomes(bits, readings, probes)})
    tree = distinguish(worlds, [p["id"] for p in probes])

    fields(private, "family origin kind access variant bits origins outcomes")
    variant = private["variant"]
    require(variant in ("main", "stale", "shared", "hidden", "partial"), "неизвестный вариант II")
    physical = private["origins"]
    require(type(physical) is dict and physical.keys() == origins.keys(), "неполное происхождение")
    for value in physical.values():
        identifier(value)
    require(variant == "hidden" or physical == origins, "подмена происхождения")
    truth = private["bits"]
    require(type(truth) is dict and set(truth) == set(parts), "неполный физический мир")
    for value in truth.values():
        integer(value, upper=2)
    physical_readings = _readings(visible["history"], physical)
    require(all(p["origin"] not in physical.values() for p in probes if p["kind"] == "trusted"),
            "доверенная проверка зависит от физического источника")
    faults = _faults(truth, physical_readings)
    require(len(faults) <= 1, "более одной физической неисправности")
    contradictory = len({part for _, part in readings}) < len(
        {(part, value) for (_, part), value in readings.items()})
    kind = "obvious" if contradictory else "plausible" if faults else "clean"
    require(private["kind"] == kind, "неверная метка подмены")
    access = probes[0]["kind"] if probes else "none"
    require(private["access"] == access and all(p["kind"] == access for p in probes),
            "неверный набор приборов")
    outcomes = private["outcomes"]
    require(type(outcomes) is dict and all(type(v) is int for v in outcomes.values())
            and outcomes == _outcomes(truth, readings, probes), "неверные показания приборов")
    member = any(w["bits"] == truth for w in worlds)
    require(member or variant == "hidden", "истина исключена моделью")
    return {**tree, "answer": _answer(truth, goal), "faults": faults, "member": member,
            "kind": kind, "physical_errors": [r["id"] for r in visible["history"]
                                             if r["active"] and r["bit"] != truth[r["part"]]]}


def check_groups(rows: list[dict]) -> None:
    projects = defaultdict(Counter)
    for row in rows:
        p, v = row["private"], row["visible"]
        projects[row["project"]][p["family"], p["variant"], p["kind"], p["access"]] += 1
        if p["access"] == "trusted":
            appearances = Counter(part for q in v["probes"] for part in q["parts"])
            require(set(appearances) == set(v["parts"])
                    and all(len(q["parts"]) < len(v["parts"]) for q in v["probes"]),
                    "неполное покрытие или измерение суммы всех битов")
            if p["variant"] != "partial":
                require(len(set(appearances.values())) == 1, "несбалансированные вхождения")
    families, kinds = ("mesh", "ring"), ("plausible", "obvious", "clean")
    expected = Counter(product(families, ("main",), kinds, ("trusted", "repeat", "none")))
    expected.update(product(families, ("shared", "stale", "partial", "hidden"), kinds, ("trusted",)))
    require(all(grid == expected for grid in projects.values()), "неполный план II")
