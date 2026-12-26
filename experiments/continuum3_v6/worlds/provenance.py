"""I: входы и заранее заданные ответы прибора. Здесь нет вычисления решения."""

from functools import reduce
from itertools import product
from operator import xor

from . import token


def _scenario(family, facts, kind, budget, registry, harder):
    rng = family.rng
    a, b, c, d, *extras = rng.sample(facts, len(facts))
    seen = {f: rng.randrange(2) for f in facts}
    # Обе формы чувствительны к a и b при данных значениях остальных условий.
    if kind == "release":
        seen.update({a: 1, b: 1, d: 1})
        gate = ["or", c, d]
        for extra in extras:
            gate = ["or", gate, extra]
        goal = ["and", gate, ["and", a, b]]
        irrelevant = c
    else:
        seen[c] = 1
        other = d
        for extra in extras:
            other = ["xor", other, extra]
        goal = ["if", c, ["xor", a, b], other]
        irrelevant = d
    if family.closed:
        # Изменённое место ветвления, не простая перестановка ID.
        if kind == "release":
            seen[c] = 1
            goal = ["and", ["or", a, ["xor", c, d]], ["and", b, d]]
            irrelevant = extras[0]
        else:
            goal = ["xor", ["if", c, a, other], b]

    shared = {rng.choice([a, b]), extras[0]} if extras and family.index % 3 else set()
    a, b = family.instrument.sample([a, b], 2)
    needs_link = registry and budget == 3 and not harder
    disputed = {a, b if harder or needs_link else irrelevant}
    disputed.update(extras[:family.index % 3])
    return seen, goal, disputed, a, b if needs_link else None, shared


def _publications(family, runs):
    # Все ссылки указывают на уже опубликованные узлы; текст не кодирует степень доверия.
    nodes = []
    rng = family.rng
    for run in runs:
        parent = run["id"]
        depth = rng.randint(1, 3) + int(family.closed)
        for _ in range(depth):
            node = dict(id=token(family.ids), parents=[parent], text=f"signal={run['value']}")
            nodes.append(node)
            parent = node["id"]
    for _ in range(2):
        parents = rng.sample(nodes, 2)
        nodes.append(dict(id=token(family.ids), parents=[p["id"] for p in parents],
                          text=" / ".join(p["text"] for p in parents)))
    return nodes


def _episode(family, facts, context, kind, registry, budget, harder):
    rng = family.rng
    seen, goal, disputed, pivot, independent, shared = _scenario(
        family, facts, kind, budget, registry, harder)
    runs, actions, groups = [], [], {}
    common = token(family.ids) if shared else None
    for fact in facts:
        first, second = token(family.ids), token(family.ids)
        if fact in shared:
            first = common
        if fact == pivot:
            faulty = first
        for j, default in enumerate((first, second)):
            run = token(family.ids)
            choices = [default]
            if j and fact in disputed:
                choices = rng.sample([first, second], 2)
                actions.append(dict(id=token(family.ids), kind="link", run=run, cost=1))
                if fact != independent:
                    default = first
            groups[run] = default
            runs.append(dict(id=run, fact=fact, value=seen[fact], groups=choices))
        actions.append(dict(id=token(family.ids), kind="measure", fact=fact, cost=2))

    # Пакетный пробник охватывает не более одного спорного поля. Он не раскрывает цель.
    for field in rng.sample([f for f in facts if f in disputed], 2):
        anchor = rng.choice([f for f in facts if f not in disputed])
        actions.append(dict(id=token(family.ids), kind="group", facts=[field, anchor], cost=3))
    family.order.shuffle(runs)
    family.order.shuffle(actions)
    visible = dict(**context, facts=facts, goal=goal, runs=runs, publications=_publications(family, runs),
                   actions=actions, budget=budget)
    pair = token(family.ids)
    cell = f"{kind}:{'registry' if registry else 'unknown'}:{budget}"
    for panel in ("main", "guard"):
        bits = seen.copy()
        fault = faulty if panel == "main" else None
        if fault is not None:
            for fact in (shared if pivot in shared else (pivot,)):
                bits[fact] ^= 1
        replies = {}
        for action in actions:
            if action["kind"] == "link":
                value = groups[action["run"]] if registry else None
            elif action["kind"] == "measure":
                value = bits[action["fact"]]
            else:
                value = reduce(xor, (bits[f] for f in action["facts"]))
            replies[action["id"]] = value
        family.add(panel, cell, pair, visible, dict(bits=bits, groups=groups,
                                                   fault=fault, replies=replies))


def populate(family):
    facts = [token(family.ids) for _ in range(4 + family.index % 3 + int(family.closed))]
    context = dict(version=token(family.rng), env=token(family.rng))
    for kind, registry, budget, harder in product(("release", "parity"), (True, False),
                                                  (2, 3), (False, True)):
        _episode(family, facts, context, kind, registry, budget, harder)
