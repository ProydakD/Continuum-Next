"""Подбор пар противоположных наблюдений без предсказания или записи в Store."""
from collections import defaultdict


def _index(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10_000:
        raise ValueError("expected 1..10000 observations")
    names = ()
    sessions = defaultdict(dict)
    known = {}
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != {"session", "factors", "outcome"}:
            raise ValueError(f"row {number}: expected session, factors, outcome")
        session, facts, value = row["session"], row["factors"], row["outcome"]
        if not isinstance(session, str) or not session.strip() or len(session) > 100:
            raise ValueError(f"row {number}: invalid session")
        if not isinstance(facts, dict) or not 1 <= len(facts) <= 32:
            raise ValueError(f"row {number}: expected 1..32 factors")
        if any(not isinstance(k, str) or not k.strip() or len(k) > 100 for k in facts):
            raise ValueError(f"row {number}: invalid factor name")
        if type(value) is not bool or any(type(v) is not bool for v in facts.values()):
            raise ValueError(f"row {number}: only boolean factors and outcomes")
        if not names:
            names = tuple(sorted(facts))
        if facts.keys() != set(names):
            raise ValueError(f"row {number}: inconsistent factor names")
        bits = sum(1 << i for i, key in enumerate(names) if facts[key])
        if known.setdefault(bits, value) != value:
            raise ValueError(f"row {number}: conflicting outcomes; separate contexts first")
        sessions[session][bits] = row
    return names, sessions


def reversals(rows: list[dict]) -> list[dict]:
    """По одной четвёрке на фактор. Каждый переход наблюдался в одной сессии.

    Сохраняем первый пример каждого знака на сессию. Если первые кандидаты
    принадлежат одной сессии, достаточно второй с любой стороны.
    """
    names, sessions = _index(rows)
    cards = []
    ordered = [(key, sorted(table)) for key, table in sorted(sessions.items())]
    for i, name in enumerate(names):
        edges = {True: [], False: []}
        mask = 1 << i
        for key, points in ordered:
            table = sessions[key]
            seen = set()
            for low in points:
                if low & mask or (high := low | mask) not in table:
                    continue
                sign = table[high]["outcome"]
                if sign != table[low]["outcome"] and sign not in seen:
                    edges[sign].append([table[low], table[high]])
                    seen.add(sign)
        options = ((gain, loss) for gain in edges[True][:2] for loss in edges[False][:2]
                   if gain[0]["session"] != loss[0]["session"])
        pair = next(options, None)
        if pair:
            cards.append(dict(factor=name, gain=pair[0], loss=pair[1]))
    return cards
