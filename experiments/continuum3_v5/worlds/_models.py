"""III. Сбалансированные пары заданий с одной заменой в исходной истории."""

from copy import deepcopy
from itertools import permutations, product

from ._project import Project


_DOMAINS = {
    "dev": ("водоснабжение", "книгохранилище"),
    "check": ("сборочная линия", "кабельная сеть"),
    "final": ("портовый терминал", "архив наблюдений"),
}
_SHAPES = {
    # семейство, число входов, длина истории
    "grid": ("B", 5, 13),
    "extra": ("B", 6, 16),
    "exact": ("A", 1, 13),
    "recover": ("C", 4, 12),
    "refuse": ("C", 4, 12),
}


def _composition(split: str, extra: bool) -> list[list[int]]:
    if split == "final":
        if extra:
            # S₃, индекс перестановки в лексикографическом порядке.
            perms = list(permutations(range(3)))
            return [[perms.index(tuple(a[i] for i in b)) for b in perms] for a in perms]
        # Неассоциативный латинский квадрат, не аддитивная группа.
        return [
            [0, 1, 2, 3, 4], [1, 0, 3, 4, 2], [2, 3, 4, 0, 1],
            [3, 4, 1, 2, 0], [4, 2, 0, 1, 3],
        ]
    k = (2 if split == "dev" else 3) + int(extra)
    return [[(i - j if extra else i + j) % k for j in range(k)] for i in range(k)]


def _cells(p: Project):
    for component, position, order in product(range(5), range(13), range(2)):
        yield "grid", component, position, order
    for component, order in product(range(6), range(2)):
        yield "extra", component, p.order.randrange(16), order
    for variant, count in (("exact", 12), ("recover", 6), ("refuse", 6)):
        _, width, length = _SHAPES[variant]
        for i in range(count):
            yield variant, p.order.randrange(width), p.order.randrange(length), i % 2


def _mirrors(p: Project, variant: str, domain: str, component: int, position: int, order: int):
    rng = p.random
    _, width, length = _SHAPES[variant]
    table = _composition(p.split, variant == "extra")
    k = len(table)
    probes = [p.token() for _ in range(k)]
    inputs = [p.token() for _ in range(width)]
    scope, version = p.token(), p.token()
    other_scope, prior_version = p.token(), p.token()

    def measurement(part):
        return dict(id=p.token(), scope=scope, version=version, input=part,
                    value=rng.randrange(k), active=True)

    facts = [measurement(part) for part in inputs]
    changed = facts.pop(component)
    if variant == "refuse":
        rng.choice(facts)["active"] = False
    # Совпадение по входу с неверной версией. Значение независимо от истины.
    facts.append(dict(measurement(rng.choice(inputs)), version=prior_version))
    if variant == "recover":
        facts.append(dict(measurement(rng.choice(inputs)), active=False))
    while len(facts) < length - 1:
        record = measurement(rng.choice(inputs))
        match rng.randrange(4):
            case 0:
                record["input"] = p.token()
            case 1:
                record["version"] = prior_version
            case 2:
                record["scope"] = other_scope
            case 3:
                record["active"] = False
        facts.append(record)
    p.order.shuffle(facts)
    facts.insert(position, changed)
    values = sorted(rng.sample(range(k), 2))
    changed["value"] = values[order]
    first = dict(domain=domain, scope=scope, version=version, inputs=inputs, table=table,
                 probes=probes, history=facts)
    second = deepcopy(first)
    second["history"][position]["value"] = values[1 - order]
    return [first, second]


def models(p: Project):
    domains = _DOMAINS[p.split]
    block = p.uid()
    # Ровно поровну областей в каждом срезе; не привязывать их к позиции/индексу.
    pools = {variant: list(domains) * n for variant, n in (
        ("grid", 65), ("extra", 6), ("exact", 6), ("recover", 3), ("refuse", 3),
    )}
    for pool in pools.values():
        p.order.shuffle(pool)
    for variant, component, position, order in _cells(p):
        domain = pools[variant].pop()
        mirrors = _mirrors(p, variant, domain, component, position, order)
        yield p.row(
            dict(mirrors=mirrors),
            dict(block=block, family=_SHAPES[variant][0], variant=variant,
                 component=component, position=position, order=order),
            project=p.uid(),
        )
