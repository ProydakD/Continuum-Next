"""IV. Факторные четвёрки миров на двух историях и двух сигналах."""

from itertools import product

from ._project import Project


_PATHS = {
    "dev": (("комплектовка", (0,)), ("упаковка", (0, 1))),
    "check": (("сортировка", (0, 1, 2)), ("раскрой", (0, 1, 0, 2))),
    "final": (("мастерская", (0, 1, 2, 3)), ("фасовка", (0, 1, 2, 0, 3, 1, 4))),
}
_SIGNALS = ("reliable", "absent", "false", "delayed", "rollback",
            "stale", "delta", "foreign", "forbidden")


def _deliver(kind, port, current, previous):
    if kind == "forbidden":
        return [dict(status="forbidden", reserve=None) for _ in range(2)]
    status = kind if kind in ("stale", "foreign", "delta") else "empty"
    value = current - previous if status == "delta" else current
    replies = [dict(status=status, reserve=None if status == "empty" else value) for _ in range(2)]
    replies[port] = dict(status="fresh", reserve=current)
    return replies


def _route(p: Project, family, domain, shape, old):
    rng = p.random
    # Подбираем числа до назначения адресов. Оба значения меняют решение на границе.
    demand = rng.randint(4, 9)
    lower = rng.randint(1, 7)
    previous, alternate = rng.sample((lower, lower + 1), 2)
    kit = [rng.randint(1, 4) for _ in range(2)]
    limits = rng.sample((lower + demand, lower + demand + rng.randint(1, 3)), 2)
    stock = [units * limit + rng.randrange(units) for units, limit in zip(kit, limits)]
    base = dict(domain=domain, task=p.token(), scope=p.token(), version=p.token(), slice=p.token(),
                probes=[p.token(), p.token()], old=old, reserve=previous,
                stock=stock, kit=kit, demand=demand)

    # Одна лишняя группа не входит в путь. Для каждого признака возможны обе
    # перестановки. В истории-близнеце ровно одна значимая группа переназначена.
    groups = [p.token() for _ in range(max(shape) + 2)]
    path = [groups[i] for i in shape]
    pivot = rng.choice([group for group in groups if path.count(group) % 2])
    flips = {group: rng.randrange(2) for group in groups}
    migrations = list(product(groups, range(2)))
    p.order.shuffle(migrations)
    starts = [rng.randrange(2) for _ in migrations]
    signal = [rng.randrange(2) for _ in path]
    other = signal.copy()
    other[rng.randrange(len(path))] ^= 1
    twins = {kind: p.uid() for kind in _SIGNALS}
    for twin_index in range(2):
        if twin_index:
            flips[pivot] ^= 1
        history = [
            dict(group=group, cue=cue, before=start, after=start ^ cue ^ flips[group])
            for (group, cue), start in zip(migrations, starts)
        ]
        for kind in _SIGNALS:
            pair = p.uid()
            backward = kind == "rollback"
            route = path[::-1] if backward else path
            for index, value_changed in product(range(2), (False, True)):
                cues = [signal, other]
                actual = cues[index][::-1] if backward else cues[index]
                shown = actual
                if kind == "absent":
                    shown = None
                elif kind == "false":
                    shown = cues[1 - index]
                elif kind == "delayed":
                    shown = [0] * len(route)
                port = old
                for group, cue in zip(route, actual):
                    port ^= flips[group] ^ cue
                current = alternate if value_changed else previous
                visible = dict(**base, history=history, path=route, signal=shown,
                               allowed=kind != "forbidden")
                yield p.row(visible, dict(
                    family=family, pair=pair, twin=twins[kind], signal_kind=kind,
                    changed=port != old, value_changed=value_changed, current=current,
                    actual=actual, port=port, responses=_deliver(kind, port, current, previous),
                ))


def routing(p: Project):
    for family, (domain, shape), old in zip(
        ("short", "long"), _PATHS[p.split], p.random.sample(range(2), 2)
    ):
        yield from _route(p, family, domain, shape, old)
