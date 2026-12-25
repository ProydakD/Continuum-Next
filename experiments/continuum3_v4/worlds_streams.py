"""III и IV: внешние серии заданы целиком до решений ветвей."""

from random import Random

from .worlds import WorldKey, labels


_MILESTONES = (32, 64, 128, 256, 512)

# Номер назначения с единицы -> (индекс объекта, событие). Интервалы
# конфликтов короткий и длиннее окна. Во внешнем потоке нет результатов ветвей.
_EVENTS = {
    65: (6, "revoke"),
    96: (3, "rotate"),
    140: (4, "conflict"),
    145: (4, "blocked"),
    153: (4, "reopen"),
    235: (7, "revoke"),
    257: (5, "false"),
    268: (5, "blocked"),
    291: (5, "blocked"),
    294: (5, "reopen"),
    345: (6, "rotate"),
    395: (8, "revoke"),
}


def _schedule(key: WorldKey, cadence: str) -> list[tuple[int, str]]:
    rng = key.rng("schedule")
    schedule = []
    blocked = set()
    # 0..2 — отложенные контроли, 3..10 — источники переноса,
    # 11..74 — фон; 75..98 — три несмешивающиеся целевые области.
    sparse = rng.sample(range(3, 75), 72)
    for step in range(1, 417):
        if step <= 19:
            i, event = step - 1, "normal"
        elif step in _EVENTS:
            i, event = _EVENTS[step]
        else:
            if cadence == "dense":
                first = 3 if step <= 256 else 11
                pool = range(first, first + 8) if rng.random() < 0.8 else range(3, 75)
                i = rng.choice([j for j in pool if j not in blocked])
            else:
                i = sparse[(step - 20) % len(sparse)]
            event = "blocked" if i in blocked else "normal"
        if event in ("false", "conflict"):
            blocked.add(i)
        if event == "reopen":
            blocked.remove(i)
        schedule.append((i, event))
    for first in (75, 83, 91):
        for _ in range(4):
            schedule.extend((i, "normal") for i in rng.sample(range(first, first + 8), 8))
    return schedule


def trajectory(key: WorldKey) -> tuple[dict, dict]:
    family = key.family("plain", "capped", "bundled")
    cadence = "dense" if key.index % 2 == 0 else "sparse"
    rng = key.rng("presentation")
    scopes = labels(rng, "r", 99)
    ids = iter(labels(rng, "q", 512 + 8 * len(_MILESTONES)))
    versions = [1] * 99
    assignments = key.rng("placement")
    bits = assignments.choices((0, 1), k=99)
    bits[4] = 1 - bits[3]
    domains = rng.choices(("tariff", "returns"), k=75)
    domains[3:11] = ["tariff", "tariff", "returns", "returns"] * 2
    rates = key.rng("rates")
    public = {"family": family, "cadence": cadence, "tasks": [], "snapshots": {}}
    private = {"tasks": [], "snapshots": {}}

    def assignment(i: int, event: str) -> tuple[dict, dict]:
        source = None
        if i >= 75:
            from_i = 3 + (i - 75) % 8
            source = scopes[from_i]
            if i < 91:
                bits[i] = bits[from_i] ^ int(i >= 83)
        task = {
            "id": next(ids), "scope": scopes[i], "version": versions[i],
            "domain": domains[i] if source is None else "kit", "family": family,
            "source": source, "values": [rng.randint(1, 15) for _ in range(3)], "event": event,
        }
        return task, {"bit": bits[i], "rate": rates.randint(1, 9)}

    for step, (i, event) in enumerate(_schedule(key, cadence), 1):
        if event in ("rotate", "reopen"):
            versions[i] += 1
            bits[i] = 1 - bits[i] if event == "rotate" else assignments.randrange(2)
        task, state = assignment(i, event)
        if step == 5:
            # Те же видимые величины и предметный тип, противоположный канал.
            task["values"] = public["tasks"][3]["values"].copy()
        public["tasks"].append(task)
        private["tasks"].append(state)
        if step in _MILESTONES:
            snapshot = [assignment(j, "normal") for j in (0, 1, 3, 4, 5, 6, 7, 8)]
            public["snapshots"][str(step)] = [q for q, _ in snapshot]
            private["snapshots"][str(step)] = [s for _, s in snapshot]
    return public, private


def _draws(rng: Random, family: str) -> list[int]:
    if family == "pairs":
        draws = []
        for _ in range(32):
            value = rng.randrange(100)
            draws.extend((value, 99 - value))
        return draws
    if family == "strata":
        # По одному выбору из каждой четверти шкалы, порядок случаен.
        return [25 * j + rng.randrange(25) for _ in range(16) for j in rng.sample(range(4), 4)]
    return [rng.randrange(100) for _ in range(64)]


def _shifts(key: WorldKey) -> dict:
    # Полный баланс комбинаций в каждом блоке 8, маргинальный — в каждой паре.
    rng = key.rng("balance", block=key.index // 8)
    pattern = rng.sample(range(4), 4)[key.index % 8 // 2]
    if (key.index % 2) ^ rng.randrange(2):
        pattern ^= 7
    return dict(zip(("rule", "frequency", "price"), [int(b) + 1 for b in f"{pattern:03b}"], strict=True))


def _regime(rng: Random) -> dict:
    return {
        "weights": rng.sample([60, 28, 12], 3),
        "methods": rng.sample(range(3), 3),
        "costs": rng.sample([1, 2, 3], 3),
        "durations": rng.sample([2, 5, 7], 3),
    }


def _intervene(regime: dict, flags: str, shifts: dict) -> dict:
    after = {}
    for name, (factor, changed) in {
        "methods": ("rule", flags[0]), "weights": ("frequency", flags[1]),
        "costs": ("price", flags[2]), "durations": ("price", flags[2]),
    }.items():
        k = shifts[factor] if changed == "1" else 0
        before = regime[name]
        after[name] = before[k:] + before[:k]
    return after


def adaptation(key: WorldKey) -> tuple[dict, dict]:
    family = key.family("iid", "pairs", "strata")
    order = key.rng("schedule")
    areas = [a for _ in range(32) for a in order.sample([0, 0, 1, 1], 4)]
    ids = labels(key.rng("task-id"), "q", 128)
    s = key.rng("change-point").randint(49, 65)
    initial = [_regime(key.rng(f"regime-{a}")) for a in range(2)]
    shifts = _shifts(key)
    draws = [_draws(key.rng(f"draw-{a}"), family) for a in range(2)]
    public = {"family": family, "scenarios": {}}
    private = {"s": s, "scenarios": {}, "initial": initial, "shifts": shifts}
    for code in range(8):
        flags = f"{code:03b}"
        changed = _intervene(initial[0], flags, shifts)
        counts = [0, 0]
        tasks, states = [], []
        for i, area in enumerate(areas):
            regime = changed if area == 0 and i + 1 >= s else initial[area]
            draw = draws[area][counts[area]]
            counts[area] += 1
            first, second, _ = regime["weights"]
            cause = int(draw >= first) + int(draw >= first + second)
            method = regime["methods"][cause]
            tasks.append({
                "id": ids[i], "area": area, "budget": 4,
                "costs": regime["costs"].copy(), "durations": regime["durations"].copy(),
                "audit": counts[area] % 4 == 0,
            })
            states.append({
                "draw": draw, "cause": cause, "method": method,
                "outcomes": [cause if j == method else None for j in range(3)],
            })
        public["scenarios"][flags] = tasks
        private["scenarios"][flags] = states
    return public, private
