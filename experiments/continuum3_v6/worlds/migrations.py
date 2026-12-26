"""III: одна история, парные ветви с общей стоимостью и независимыми снимками."""

from itertools import product

from . import token


def _links(family, count):
    rng = family.rng
    services = [token(rng) for _ in range(4)]
    contracts = [token(rng) for _ in range(1 + family.index % 3)]
    names = [token(rng) for _ in range(count // 4)]
    environments = [token(rng), token(rng)]
    version = token(rng)
    links = []
    for i in range(count):
        parents = rng.sample(links, min(len(links), rng.randrange(3)))
        if family.closed:
            # Новый граф: в каждой службе есть зависимость от предыдущего участника.
            parents = links[max(0, i - 4):i] if i >= 4 else []
        links.append(dict(id=token(family.ids), source=services[(i // 2) % 4],
                          version=version, env=environments[i % 2],
                          condition=token(rng), field=names[(i // 2) % len(names)],
                          contract=rng.choice(contracts), depends=[p["id"] for p in parents],
                          old=rng.randrange(2)))
    family.order.shuffle(links)
    return links


def _schedule(family, links, passes, order, ratio):
    rng = family.rng
    steps = []
    for wave in range(passes):
        batch = rng.sample(links, len(links))
        if order == "skew":
            first_service = rng.choice(links)["source"]
            batch.sort(key=lambda link: link["source"] != first_service)
        if family.closed:
            batch = batch[wave::2] + batch[:wave] + batch[wave + 1::2]
        for link in batch:
            costs = [1, ratio]
            rng.shuffle(costs)
            steps.append(dict(link=link["id"], object=token(family.ids),
                              costs=costs, allowed=True))
    return steps


def _shifts(family, links, level, steps, order):
    """Пара level=1 условна: первые два результата совпадают, третий различается."""
    rng = family.instrument
    count = len(links)
    bulk = (count // 2, 3 * count // 4, 7 * count // 8)[level]
    sparse = (1, 2, count // 4)[level]
    all_ids = [link["id"] for link in links]
    if level == 1:
        shared = [step["link"] for step in steps[:2]]
        prefix = shared + [steps[2]["link"]]
        return prefix + rng.sample([k for k in all_ids if k not in prefix], bulk - 3), shared
    # В одних сценариях исключения сгруппированы по службе, в других распределены.
    shuffled = rng.sample(links, count)
    if order == "skew":
        focus = rng.choice(links)
        key = "contract" if family.closed else "source"
        shuffled.sort(key=lambda link: link[key] != focus[key])
    return [link["id"] for link in shuffled[:bulk]], rng.sample(all_ids, sparse)


def populate(family):
    count = (16, 32)[family.index % 2]
    passes = (2, 4, 4, 2)[family.index % 4]
    links = _links(family, count)
    paid = {link["id"]: link["old"] for link in links}
    for level, order, ratio in product(range(3), ("uniform", "skew"), (1, 2, 5)):
        steps = _schedule(family, links, passes, order, ratio)
        signals = ("global", "partial", "none")
        signal = signals[(level + (1, 2, 5).index(ratio) + (order == "skew") + family.index) % 3]
        visible = dict(links=links, signal=signal, steps=steps)
        pair = token(family.ids)
        cell = f"{level}:{order}:{ratio}"
        for panel, changed in zip(("main", "guard"), _shifts(family, links, level, steps, order)):
            routes = {s["object"]: paid[s["link"]] ^ int(s["link"] in changed) for s in steps}
            family.add(panel, cell, pair, visible, dict(routes=routes, changed=changed))
