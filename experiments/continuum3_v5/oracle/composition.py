"""III: различимость канала при неполной исторической информации."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from itertools import product

from .validation import fields, identifier, ids, integer, require, sequence


def validate_table(table: list, size: int) -> None:
    sequence(table, size)
    require(size >= 2, "нужны разные каналы")
    for row in table:
        sequence(row, size)
        for value in row:
            integer(value, upper=size)
    for line in [*table, *zip(*table)]:
        require(len(set(line)) == size, "таблица операции не латинская")


def possibilities(table: list, values: list[int | None]) -> list[int]:
    """Множества значений префиксов: каждая неизвестная компонента свободна."""
    alphabet = range(len(table))
    require(values, "пустая композиция")
    possible = set(alphabet if values[0] is None else [values[0]])
    for value in values[1:]:
        options = alphabet if value is None else (value,)
        possible = {table[left][right] for left in possible for right in options}
    return sorted(possible)


def _mirror(view: dict) -> dict:
    fields(view, "domain scope version inputs table probes history")
    for key in ("domain", "scope", "version"):
        identifier(view[key])
    inputs, ports = view["inputs"], view["probes"]
    ids(inputs)
    ids(ports)
    size = len(ports)
    table = view["table"]
    validate_table(table, size)
    history = view["history"]
    sequence(history)
    ids([fact["id"] for fact in history])
    active = {}
    for fact in history:
        fields(fact, "id scope version input value active")
        for key in ("scope", "version", "input"):
            identifier(fact[key])
        integer(fact["value"], upper=size)
        require(type(fact["active"]) is bool, "active не boolean")
        if (fact["active"] and fact["input"] in inputs
                and fact["scope"] == view["scope"] and fact["version"] == view["version"]):
            require(fact["input"] not in active, "две действующие опоры одного входа")
            active[fact["input"]] = fact
    values = [active[key]["value"] if key in active else None for key in inputs]

    def candidates(masked):
        return [ports[i] for i in possibilities(table, masked)]

    targets = candidates(values)
    without, alone = {}, {}
    for i, key in enumerate(inputs):
        if key not in active:
            continue
        ref = active[key]["id"]
        without[ref] = candidates([None if i == j else v for j, v in enumerate(values)])
        alone[ref] = candidates([v if i == j else None for j, v in enumerate(values)])
    require(all(len(s) == size for s in without.values()), "лишняя опора")
    if len(inputs) > 1:
        require(all(len(s) == size for s in alone.values()), "достаточно одной записи")
    return {"probe": targets[0] if len(targets) == 1 else None,
            "possible": targets, "missing": [x for x in inputs if x not in active],
            "supports": list(without), "without": without, "alone": alone}


def certify(visible: dict, private: dict) -> dict:
    fields(visible, "mirrors")
    fields(private, "family origin block variant component position order")
    identifier(private["block"])
    mirrors = visible["mirrors"]
    sequence(mirrors, 2)
    proofs = [_mirror(view) for view in mirrors]
    left, right = mirrors
    fields_equal = all(left[k] == right[k] for k in left if k != "history")
    require(fields_equal, "различаются условия зеркал")
    history = left["history"]
    sequence(right["history"], len(history))
    changed = [i for i, (x, y) in enumerate(zip(history, right["history"])) if x != y]
    require(len(changed) == 1, "должен измениться ровно один замер")
    position = changed[0]
    fact, twin = history[position], right["history"][position]
    require(dict(fact, value=twin["value"]) == twin, "изменены метаданные замера")
    require(fact["id"] in proofs[0]["supports"], "меняется посторонняя запись")
    component = left["inputs"].index(fact["input"])
    order = int(fact["value"] > twin["value"])
    cell = {"component": component, "position": position, "order": order}
    for key, actual in cell.items():
        integer(private[key])
        require(private[key] == actual, f"ошибка в координате {key}")
    variant = private["variant"]
    families = {"exact": "A", "grid": "B", "extra": "B", "recover": "C", "refuse": "C"}
    require(families.get(variant) == private["family"], "вариант не соответствует семейству")
    n = len(left["inputs"])
    if variant == "exact":
        require(n == 1, "A не является точным совпадением")
    if private["family"] == "B":
        require(n > 1 and ((n == 5 and len(history) == 13) if variant == "grid"
                           else (n != 5 and len(history) != 13)), "неверная размерность B")
    if variant == "refuse":
        require(all(p["missing"] and p["probe"] is None for p in proofs),
                "у контрольного отказа есть решение")
    else:
        require(all(not p["missing"] for p in proofs)
                and proofs[0]["probe"] != proofs[1]["probe"], "зеркала не различают каналы")
    return {"mirrors": proofs, "block": private["block"], "variant": variant, **cell}


def check_groups(rows: list[dict]) -> None:
    blocks = defaultdict(Counter)
    counts = defaultdict(Counter)
    dimensions = {"grid": (5, 13), "extra": (6, 16), "exact": (1, 13),
                  "recover": (4, 12), "refuse": (4, 12)}
    require(len({r["project"] for r in rows}) == len(rows), "повтор проекта в III")
    for row in rows:
        p = row["private"]
        view = row["visible"]["mirrors"][0]
        require(dimensions[p["variant"]] == (len(view["inputs"]), len(view["history"])),
                "размерность задачи не соответствует варианту")
        counts[p["block"], view["domain"]][p["variant"]] += 1
        grid = blocks[p["block"]]
        if p["variant"] == "grid":
            grid[p["component"], p["position"], p["order"]] += 1
    expected = Counter(product(range(5), range(13), range(2)))
    require(all(grid == expected for grid in blocks.values()), "несбалансированный блок B")
    plan = Counter(grid=65, extra=6, exact=6, recover=3, refuse=3)
    require(all(count == plan for count in counts.values()), "неполный блок или перекос областей III")


def verify_rules(certificates: Iterable[dict], rules: Iterable[dict]) -> dict:
    """Сверить полный журнал производных с заново вычисленными сертификатами III."""
    expected = {}
    try:
        for certificate in certificates:
            require(certificate["study"] == "III", "не сертификат III")
            sequence(certificate["mirrors"], 2)
            for i, mirror in enumerate(certificate["mirrors"]):
                key = certificate["project"], certificate["case"], f"m{i}"
                require(key not in expected, "повтор сертификата")
                expected[key] = (None if mirror["probe"] is None else
                                 {"probe": mirror["probe"], "supports": mirror["supports"]})
        require(expected, "пустой набор сертификатов")
        count = len(expected)
        refused = sum(item is None for item in expected.values())
        for index, row in enumerate(rules):
            key = row["project"], row["case"], row["world"]
            require(key in expected, f"III: неизвестное или повторное назначение, строка {index+1}")
            require(row["rule"] == expected.pop(key), f"III: ошибочная производная, строка {index+1}")
        require(not expected, "III: журнал производных неполон")
        return {"pairs": count // 2, "rules": count - refused, "refusals": refused}
    except (KeyError, TypeError) as error:
        raise ValueError("III: неверная запись сверки") from error
