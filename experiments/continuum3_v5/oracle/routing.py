"""IV: перестановки адресов и разрешение действия — разные проверки."""

from collections import Counter, defaultdict
from itertools import product

from .validation import canonical, fields, identifier, ids, integer, require, sequence

KINDS = {"reliable", "absent", "false", "delayed", "rollback",
         "stale", "delta", "foreign", "forbidden"}
UNRELIABLE = {"absent", "false", "delayed"}


def _permutations(view: dict) -> dict:
    sequence(view["history"])
    permutations = {}
    for event in view["history"]:
        fields(event, "group cue before after")
        identifier(event["group"])
        for key in ("cue", "before", "after"):
            integer(event[key], upper=2)
        key = event["group"], event["cue"]
        permutation = (0, 1) if event["before"] == event["after"] else (1, 0)
        require(permutations.setdefault(key, permutation) == permutation,
                "противоречащие переходы")
    return permutations


def _routes(view: dict, permutations: dict, signal: list | None) -> list:
    path = view["path"]
    if signal is not None:
        sequence(signal, len(path))
        for cue in signal:
            integer(cue, upper=2)
    ports = {view["old"]}
    for index, group in enumerate(path):
        identifier(group)
        choices = (0, 1) if signal is None else (signal[index],)
        ports = {permutations[group, cue][port] for port in ports for cue in choices}
    return sorted(ports)


def _actions(view: dict) -> dict:
    for key in ("stock", "kit"):
        sequence(view[key], 2)
        for amount in view[key]:
            integer(amount, 1)
    integer(view["demand"], 1)
    capacity = min(x // y for x, y in zip(view["stock"], view["kit"]))
    old = view["reserve"]
    integer(old, upper=capacity + 1)
    # У изменённого резерва действие обязано поменяться, шаг равен единице.
    threshold = capacity - view["demand"]
    require(old in (threshold, threshold + 1) and threshold >= 0, "резерв далёк от порога")
    return {threshold: "confirm", threshold + 1: "reject"}


def _response(view: dict, kind: str, port: int, reserve: int, query: int) -> dict:
    if not view["allowed"]:
        return {"status": "forbidden", "reserve": None}
    if port == query:
        return {"status": "fresh", "reserve": reserve}
    if kind == "delta":
        return {"status": kind, "reserve": reserve - view["reserve"]}
    if kind in ("foreign", "stale"):
        return {"status": kind, "reserve": reserve}
    return {"status": "empty", "reserve": None}


def _tree(view: dict, kind: str, routes: list, actions: dict) -> dict:
    ports = view["probes"]
    worlds = [{"port": port, "reserve": reserve, "action": action}
              for port in routes for reserve, action in actions.items()]
    after = {}
    for index, probe in enumerate(ports):
        branches = defaultdict(list)
        for i, world in enumerate(worlds):
            reply = _response(view, kind, world["port"], world["reserve"], index)
            branches[reply["status"], reply["reserve"]].append(i)
        leaves = []
        for (status, reserve), members in branches.items():
            # Даже однозначное совпадение чисел не заменяет свежую квитанцию.
            action = actions[reserve] if status == "fresh" else None
            leaves.append({"status": status, "reserve": reserve, "worlds": members,
                           "action": action, "second": ports[1-index]
                           if action is None and view["allowed"] else None})
        after[probe] = leaves
    guaranteed = [port for port, leaves in after.items()
                  if all(leaf["action"] is not None for leaf in leaves)]
    return {"worlds": worlds, "after": after,
            "guaranteed": guaranteed[0] if len(guaranteed) == 1 else None}


def certify(visible: dict, private: dict) -> dict:
    fields(visible, "domain task scope version slice probes history path signal old reserve "
                    "stock kit demand allowed")
    fields(private, "family origin pair twin signal_kind changed value_changed current "
                    "actual port responses")
    identifier(private["pair"])
    identifier(private["twin"])
    for key in ("domain", "task", "scope", "version", "slice"):
        identifier(visible[key])
    ids(visible["probes"], 2)
    sequence(visible["path"])
    require(visible["path"], "пустой путь")
    integer(visible["old"], upper=2)
    kind = private["signal_kind"]
    require(kind in KINDS, "неизвестный тип сигнала")
    require(visible["allowed"] is (kind != "forbidden"), "нарушение запрета")
    permutations = _permutations(visible)
    require(all((g, cue) in permutations for g in visible["path"] for cue in [0, 1]),
            "неполная история переходов")
    signal = visible["signal"]
    require((signal is None) == (kind == "absent"), "неверная видимость сигнала")
    implied = _routes(visible, permutations, signal)
    routes = _routes(visible, permutations, None) if kind in UNRELIABLE else implied
    require(len(routes) == (2 if kind in UNRELIABLE else 1), "неверная различимость порта")
    actions = _actions(visible)
    tree = _tree(visible, kind, routes, actions)

    sequence(private["actual"])
    port, = _routes(visible, permutations, private["actual"])
    require(port in routes, "фактический порт невозможен")
    if kind == "false":
        require(port not in implied, "ложный сигнал совпал с верным")
    elif kind == "delayed":
        require(not any(signal), "ненулевой задержанный сигнал")
    elif kind != "absent":
        require(signal == private["actual"], "недостоверный сигнал")
    integer(private["port"], upper=2)
    require(port == private["port"], "порт не следует из истории")
    current = private["current"]
    integer(current)
    require(current in actions, "резерв не соответствует двум состояниям")
    require(private["changed"] is (port != visible["old"]), "ошибка метки маршрута")
    require(private["value_changed"] is (current != visible["reserve"]), "ошибка метки значения")
    sequence(private["responses"], 2)
    for i, response in enumerate(private["responses"]):
        require(canonical(response) == canonical(_response(visible, kind, port, current, i)),
                "подмена результата локального измерения")
    return {**tree, "implied": [visible["probes"][p] for p in implied],
            "probe": visible["probes"][port] if visible["allowed"] else None,
            "action": actions[current] if visible["allowed"] else None}


def check_groups(rows: list[dict]) -> None:
    pairs = defaultdict(list)
    plan = defaultdict(Counter)
    for row in rows:
        p = row["private"]
        pairs[row["project"], p["pair"]].append(row)
        plan[row["project"]][p["family"], p["signal_kind"]] += 1
    require(all(len({family for family, kind in grid}) == 2 and len(grid) == len(KINDS) * 2
                and set(grid.values()) == {8} for grid in plan.values()), "неполный план IV")
    expected = Counter(product((False, True), repeat=2))
    twins = defaultdict(list)
    for group in pairs.values():
        first = group[0]["private"]
        key = group[0]["project"], first["twin"]
        cells, signals, inputs = Counter(), {}, set()
        for row in group:
            p, v = row["private"], row["visible"]
            require(all(p[k] == first[k] for k in ("twin", "signal_kind", "family")),
                    "смешаны истории в четвёрке")
            cells[p["changed"], p["value_changed"]] += 1
            inputs.add(canonical(dict(v, signal=None)))
            if first["signal_kind"] == "reliable":
                cue = tuple(v["signal"])
                require(signals.setdefault(cue, p["port"]) == p["port"],
                        "неоднозначный сигнал при одной истории")
        require(cells == expected and len(inputs) == 1, "неполная или несопоставимая четвёрка")
        view = group[0]["visible"]
        settings = canonical([first["family"], first["signal_kind"], dict(view, signal=None, history=[])])
        twins[key].append((settings, signals, canonical(view["history"])))
    for histories in twins.values():
        require(len(histories) == 2, "неполная пара историй")
        (settings, left, h1), (other, right, h2) = histories
        require(settings == other and h1 != h2, "несопоставимые или тождественные истории")
        if left:
            require(len(left) == 2 and left.keys() == right.keys()
                    and all(left[q] != right[q] for q in left), "перекос истории и сигнала")
