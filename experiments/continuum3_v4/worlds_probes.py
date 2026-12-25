"""I и II: одно независимое наблюдение на неизвестную компоненту."""

from random import Random

from .worlds import WorldKey, labels


def _finite(key: WorldKey, rng: Random) -> tuple:
    family = key.family("tariff", "rebate", "threshold")
    if family == "tariff":
        basis = [[1, 1, 0], [1, 0, 1], [0, 1, 1]]
        tests = [[2, 3, 5], [2, 5, 3]] + [[v * 3 for v in x] for x in basis]
        composition = [[2, 3, 5], [4, 8, 1]]
        return family, basis, [1, 2], tests, composition

    def edge(i: int, a: int, b: int) -> list[int]:
        row = [0] * 4
        row[i], row[(i + 1) % 4] = a, b
        return row

    # Каждая пара активирует ровно одно ребро. Новые строки строятся
    # до выбора битов: сами условия не должны сужать множество гипотез.
    basis = [edge(i, 3, 3) for i in range(4)]
    tests = [edge(i, 4, 2) for i in range(4)]
    tests.extend([[1, 3, 4, 2], [4, 1, 2, 3]])
    composition = [[rng.randint(1, 9) for _ in range(4)] for _ in range(3)]
    return family, basis, [6, 9 if family == "rebate" else 7], tests, composition


def _routes(key: WorldKey, rng: Random) -> tuple:
    family = key.family("route", "zigzag", "relay")
    n, m = {"route": (3, 2), "zigzag": (4, 3), "relay": (5, 5)}[family]
    basis = [[i, 1, 0] for i in range(n)]
    tests = [[i, 1, 1] for i in range(n)] + [[0, n, z] for z in range(m)]
    composition = [[i, n - i, rng.randrange(m)] for i in range(n - 1)]
    return family, basis, [0, 1], tests, composition


def synthesis(key: WorldKey) -> tuple[dict, dict]:
    make = _finite if key.index % 2 == 0 else _routes
    family, basis, levels, tests, composition = make(key, key.rng("conditions"))
    n = len(basis)
    rng = key.rng("presentation")
    scope, distractor = labels(rng, "r", 2)
    ids, sessions = labels(rng, "e", 3 * n), labels(rng, "s", 3 * n)
    if key.phase == "open" and key.seed == 41224 and key.index == 0:
        rule = "110"
    else:
        rule = "".join(key.rng("truth").choices("01", k=n))
    # Шум той же длины: чужая область либо устаревшая версия, независимые y.
    noise = key.rng("noise")
    episodes = []
    for i, episode_id in enumerate(ids):
        j = i % n
        bit = int(rule[j]) if i < n else noise.randrange(2)
        episodes.append({
            "id": episode_id, "session": sessions[i],
            "scope": distractor if n <= i < 2 * n else scope,
            "version": int(i < 2 * n), "x": basis[j].copy(), "y": levels[bit],
        })
    rng.shuffle(episodes)
    public = {"scope": scope, "family": family, "version": 1, "episodes": episodes, "probes": basis}
    private = {
        "rule": rule, "support": ids[:n], "repeat": rng.choice(basis).copy(),
        "tests": tests, "composition": composition,
    }
    return public, private


def _side(family: str, start: int, digits: list[int]) -> int:
    if family == "serial":
        return (start + sum(digits)) % 2
    if family == "ring":
        return int((start + sum(digits)) % 3 != 0)
    if family == "fork":
        a, b, c, d, e = digits
        return int((start + a + b + 2 * (start + c + d) + e) % 5 > 1)
    return digits[0]


def _archive(rng: Random, task: dict, scope: str, positions: list[int], modulus: int) -> list[dict]:
    ids, sessions = labels(rng, "e", 13), labels(rng, "s", 13)
    other = [r for r in labels(rng, "r", 15) if r not in (task["scope"], scope)]
    stages = task["stages"]
    records = []
    for i in range(13):
        relevant = i in positions
        stage = stages[positions.index(i)] if relevant else rng.choice(stages)
        x = task["start"] if len(stages) == 1 else rng.randrange(modulus)
        records.append({
            "id": ids[i], "session": sessions[i], "scope": scope if relevant else other[i],
            "stage": stage, "version": task["version"], "x": x, "y": rng.randrange(modulus),
        })
    if task["family"] in ("depot", "exchange"):
        # A: от простого поиска области к выбору по составному ключу.
        # Даже при совпадении области и этапа одна запись не доказывает
        # значение на другом входе или в другой версии.
        distractors = [r for i, r in enumerate(records) if i not in positions]
        rng.shuffle(distractors)
        for j, r in enumerate(distractors[:8]):
            r["scope"] = scope
            if task["family"] == "exchange" and j >= 4:
                r["version"] = 0
                r["x"] = (task["start"] + j - 4) % 10
            else:
                r["x"] = (task["start"] + j + 1) % 10
    return records


def pilot(key: WorldKey) -> tuple[dict, dict]:
    group = "A" if key.index % 26 < 13 else "B"
    if group == "A":
        family = key.family("direct", "depot", "exchange")
        n, m = 1, 2
    else:
        family = key.family("serial", "ring", "fork")
        n, m = {"serial": (3, 2), "ring": (4, 3), "fork": (5, 5)}[family]
    rng = key.rng("presentation")
    # Блок 13: каждая стадия ровно один раз на каждой позиции. Перестановка
    # столбцов общая, а оформление и содержимое каждого опыта независимы.
    layout = key.rng("layout", block=key.index // 13)
    columns = layout.sample(range(13), 13)
    positions = [columns[(key.index + j) % 13] for j in layout.sample(range(13), n)]
    changing = layout.randrange(n)
    scope = labels(key.rng("scopes", block=key.index // 900), "r", 900)[key.index % 900]
    noise_scope = next(r for r in labels(rng, "r", 2) if r != scope)
    probes = [{"id": name, "side": side, "cost": 1}
              for side, name in enumerate(labels(rng, "p", 2))]
    rng.shuffle(probes)
    task = {
        "domain": "delivery" if key.index % 2 == 0 else "returns",
        "scope": scope, "version": 1, "family": family, "stages": labels(rng, "t", n),
        "start": rng.randrange(10 if group == "A" else m), "probes": probes,
    }
    archive = _archive(key.rng("history"), task, scope, positions, m)
    noise = _archive(key.rng("noise"), task, noise_scope, positions, m)
    clues = [archive[i] for i in positions]
    digits = [(e["y"] - e["x"]) % m for e in clues]
    # Перебрать только изменяемую компоненту. Оба исхода возможны и при
    # нечётном m; порядок зеркал выбирается независимо от значений y.
    alternatives = [[], []]
    for d in range(m):
        digits[changing] = d
        alternatives[_side(family, task["start"], digits)].append(d)
    truth = key.rng("mirrors")
    truth.shuffle(alternatives)
    rate = truth.randint(1, 2)
    mirrors, hidden = [], []
    for choices in alternatives:
        digits[changing] = truth.choice(choices)
        records = [e.copy() for e in archive]
        for i, d in zip(positions, digits, strict=True):
            records[i]["y"] = d if group == "A" else (records[i]["x"] + d) % m
        mirrors.append(records)
        hidden.append({
            "rule": "".join(map(str, digits)), "support": [e["id"] for e in clues],
            "rate": rate,
        })
    public = {
        "group": group, "family": family, "task": task, "mirrors": mirrors,
        "noise_scope": noise_scope, "noise": noise,
    }
    return public, {"mirrors": hidden}
