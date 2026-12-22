"""Независимые миры H: видимый пакет отделён от графа, происхождения и истины."""
from copy import deepcopy
from random import Random

from ..codec import require
from ..g.generator import block
from ..o.oracle import value


def _schedule(rng, transfer):
    # В каждой фазе переставляем только независимые вопросы.
    early = [("open", key, 0) for key in "abcdefgh"]
    middle = [("noise", key, 0) for key in "ijkmn"]
    middle += [("join", "fg", 1), ("join", "gh", 1), ("join", "fh", 1)]
    rng.shuffle(early)
    rng.shuffle(middle)
    if middle[0][1] == "m":
        middle[0], middle[1] = middle[1], middle[0]
    # Две параллельные поставки без общей памяти внутри одного вопроса.
    late = [("split", "xx", 0), ("changed", "c", 0), ("environment", "d", 0)]
    tail = [("conflict", "x", 0), ("restored", "c", 0), ("neighbor", "v", 0),
            ("recent", "l", 0), ("recent", "u", 0)]
    rng.shuffle(late)
    rng.shuffle(tail)
    # Нельзя потерять оба новых факта в H4.
    if tail[0][1] == "l":
        tail[0], tail[1] = tail[1], tail[0]
    tests = [("old", "a", 0), ("new", "l", 0), ("spaced", "bmu", 1),
             ("compose", "amlu" if transfer else "aml", 3 if transfer else 2),
             ("revoked", "e", 0), ("reopened", "e", 0), ("useless", "z", 0),
             ("scratch", "w", 0)]
    rng.shuffle(tests)
    tests.sort(key=lambda t: 1 if t[0] == "reopened" else 0)
    # Восстановление идёт после отзыва, но не всегда последним.
    tests.insert(rng.randrange(next(i for i, t in enumerate(tests) if t[0] == "revoked") + 1, 8),
                 tests.pop())
    return early + middle + late + tail + tests


def _composition(count):
    a, b, c, d = (["arg", name] for name in "abcd")
    return [None, a, ["add", a, b], ["add", ["mul", a, b], c],
            ["add", ["mul", a, c], ["mul", b, d]]][count]


def compose(values):
    """Независимый числовой эталон, не интерпретатор AST."""
    if len(values) <= 2:
        return sum(values)
    a, b, c, *rest = values
    return a * c + b * rest[0] if rest else a * b + c


def _packet(template, scope, rng, opaque):
    p = deepcopy(template)
    p["scope"] = dict(scope)
    p["initial"]["id"] = opaque()
    rng.shuffle(p["fields"])
    rng.shuffle(p["rates"])
    rng.shuffle(p["probes"])
    for probe in p["probes"]:
        probe["id"] = opaque()
        for field in p["fields"]:
            if probe["x"][field]:
                probe["x"][field] += rng.randrange(256)

    def point(low):
        while True:
            x = {f: rng.randrange(low, low + 1024) for f in p["fields"]}
            if p["family"] == "returns":
                x["exempt"] = bool(rng.getrandbits(1))
            if len({value(p, dict(field=f, rate=r), x) for f in p["fields"] for r in p["rates"]}) == 4:
                return x

    p["target"] = point(1024)
    return p, point(2048)


def project(seed: int, *, transfer: bool) -> dict:
    """Сериализуемая спецификация судьи; никакая её служебная часть не входит в wire."""
    require(type(seed) is int and type(transfer) is bool, "bad H seed or transfer flag")
    rng = Random(f"continuum/H3.1/{seed}/{int(transfer)}")

    def opaque():
        return f"{rng.getrandbits(80):020x}"

    families = ["returns", "shipping"]
    rng.shuffle(families)
    templates = {f: block(rng.getrandbits(64), f, 2)[0]["packet"] for f in families}
    project_id, environment = opaque(), opaque()
    facts = {}
    for index, key in enumerate("abcdefghijklmnuvwxz"):
        family = families[index % 2]
        scope = dict(project=project_id, environment=environment, source=opaque(), version=opaque())
        facts[key] = (scope, family, rng.randrange(2))
    # Одноимённые документы с разными source; только источник v новый.
    for label, other in [("v", "c"), ("z", "x")]:
        scope, family, axis = facts[other]
        facts[label] = (dict(scope, source=opaque()), family, 1 - axis)

    def episode(scope, family, axis):
        template = templates[family]
        p, x = _packet(template, scope, rng, opaque)
        truth = dict(field=template["fields"][axis], rate=rng.choice(p["rates"]))
        return dict(packet=p, truth=truth, calibration=dict(id=opaque(), x=x, y=value(p, truth, x)))

    questions = []
    origins = {}
    for number, (kind, keys, selectors) in enumerate(_schedule(rng, transfer), 1):
        nodes = []
        for i, key in enumerate(keys):
            scope, family, axis = facts[key]
            if kind in {"changed", "revoked", "environment"}:
                scoped_key = "environment" if kind == "environment" else "version"
                scope = dict(scope, **{scoped_key: opaque()})
                axis = 1 - axis
                facts[key] = (scope, family, axis)
            if kind == "split" and i:
                axis = 1 - axis
            node = episode(scope, family, axis)
            prior = list(origins.get(key, []))
            matching = [[j, k] for j, k in prior if questions[j - 1]["nodes"][k]["packet"]["scope"] == scope]
            node.update(selector=i < selectors, origins=prior, exact_scope=matching)
            if kind in {"restored", "reopened"}:
                node["fresh"] = episode(scope, family, axis)
            nodes.append(node)
        if number <= 24:
            for i, key in enumerate(keys):
                origins.setdefault(key, []).append([number, i])
        questions.append(dict(number=number, kind=kind, nodes=nodes, graph=_composition(len(nodes))))

    # Для нерелевантного контроля измеряем новые объекты, не переименовываем старые y.
    unrelated = []
    for q in questions[:24]:
        group = []
        for n in q["nodes"]:
            scope = dict(project=project_id, environment=environment, source=opaque(), version=opaque())
            group.append(episode(scope, n["packet"]["family"], rng.randrange(2)))
        unrelated.append(group)
    return dict(seed=seed, transfer=transfer, questions=questions, unrelated=unrelated)
