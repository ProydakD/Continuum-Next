"""I. Общий исходный снимок и повторные встречи независимых новых объектов."""

from itertools import product

from ._project import Project


PRICE_PAIRS = ((1, 1), (1, 2), (2, 1))
_GROUPS = {"dev": (2, 2), "check": (3, 2), "final": (3, 3, 2)}
_MAIN = ("stable", "single", "several", "group", "all", "independent")
_DIAGNOSTICS = ("return", "missing", "rename")
_CYCLES = 6


def _visits(p: Project, groups: list[list[int]], busy: int) -> list[int]:
    pools = [group.copy() for group in groups]
    for group in pools:
        if busy in group:
            group.extend([busy, busy])
        p.order.shuffle(group)
    p.order.shuffle(pools)
    flat = [item for group in pools for item in group]
    if p.split == "dev":
        p.order.shuffle(flat)
    elif p.split == "check":
        flat = [group[i] for i in range(max(map(len, pools))) for group in pools if i < len(group)]
    # В отложенном семействе встречи внутри группы идут подряд.
    return flat


def applicability(p: Project):
    rng = p.random
    sizes = _GROUPS[p.split]
    history, groups, links = [], [], []
    for size in sizes:
        group = p.token()
        groups.append([])
        for _ in range(size):
            shared = dict(source=p.token(), group=group, version=p.token(), condition=p.token())
            groups[-1].append(len(links))
            history.append(dict(**shared, object=p.token(), channel=rng.randrange(2), cost=1))
            links.append(dict(**shared, target=p.token(), revision=p.token(), invert=rng.randrange(2)))
    indices = list(range(len(links)))
    suggestions = [record["channel"] ^ link["invert"] for record, link in zip(history, links)]
    p.order.shuffle(history)

    # Зафиксировать воздействия независимо от календаря и цен всех ветвей.
    one = rng.choice(indices)
    two = [rng.choice(group) for group in rng.sample(groups, 2)]
    changes = {
        "stable": [], "single": [one], "several": two, "group": rng.choice(groups),
        "all": indices, "independent": [i for i in indices if rng.randrange(2)],
        "return": indices, "missing": indices, "rename": [],
    }
    onset = rng.choice((1, 2))
    recovery = rng.choice((4, 5))
    renamed = rng.choice(indices)
    alias = p.token()
    busy = rng.choice(indices)
    base_prices, *new_prices = PRICE_PAIRS
    initial = _visits(p, groups, -1)
    initial_objects = [p.token() for _ in initial]
    ban = rng.randrange(len(initial))
    for frequency in (False, True):
        visits = [_visits(p, groups, busy if frequency else -1) for _ in range(_CYCLES - 1)]
        length = len(visits[0])
        bounds = [0] + [len(initial) + i * length for i in range(_CYCLES)]
        calendar = initial + [i for cycle in visits for i in cycle]
        objects = initial_objects + [p.token() for _ in calendar[len(initial):]]
        shifts = [rng.choice(new_prices) for _ in calendar]
        timeouts = set(rng.sample(range(bounds[onset], len(calendar)), len(indices)))
        plans = list(product(_MAIN, (False, True)))
        if not frequency:
            plans.extend((mode, False) for mode in _DIAGNOSTICS)
        for mode, price in plans:
            start = 0 if mode == "stable" else bounds[onset]
            end = 0 if mode == "stable" else bounds[recovery if mode == "return" else _CYCLES]
            aliases = {alias: links[renamed]["source"]} if mode == "rename" else {}
            steps, truth, responses = [], [], []
            for t, i in enumerate(calendar):
                inside = start <= t < end
                prices = shifts[t] if price and t >= len(initial) else base_prices
                step = dict(**links[i], object=objects[t], prices=list(prices), allowed=t != ban)
                if mode == "rename" and inside and i == renamed:
                    step["source"] = alias
                channel = suggestions[i] ^ int(inside and i in changes[mode])
                reply = ["empty", "empty"]
                reply[channel] = "timeout" if mode == "missing" and t in timeouts else "fresh"
                steps.append(step)
                truth.append(channel)
                responses.append(reply if step["allowed"] else ["forbidden", "forbidden"])
            yield p.row(
                dict(history=history, steps=steps),
                dict(family="links", regime=mode, frequency=frequency, price=price,
                     aliases=aliases, start=start, end=end, truth=truth, responses=responses),
            )
