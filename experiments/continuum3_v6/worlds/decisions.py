"""VI: отражение меняет только одно условие снимка, а не каталог действий."""

from random import Random

from . import token


def populate(family):
    rng = family.rng
    version, env = token(rng), token(rng)
    # Внутри проекта часть адресов, запусков и опор повторяется. Эта структура
    # формируется до назначения двух значений сигнала и одинакова для обоих зеркал.
    graph = Random(family.project + ":overlap")
    pools = {key: [token(graph) for _ in range(graph.randint(2, 5))]
             for key in ("map", "run", "support", "env")}
    for kind, field in (("map", "map"), ("copy", "run"), ("revoke", "support"), ("env", "env")):
        pair = token(family.ids)
        signals = [token(rng), token(rng)]
        actions = []
        # На части семейств у каждого маршрута два равноценных локальных прибора.
        for value in signals:
            for _ in range(1 + (family.index % 2)):
                option = dict(id=token(family.ids), cost=1)
                for key in pools:
                    fresh = token(rng)
                    option[key] = graph.choice(pools[key]) if graph.random() < 0.8 else fresh
                option[field] = value
                actions.append(option)
        family.order.shuffle(actions)
        for signal in signals:
            snapshot = dict(version=version, env=env, allowed=True, kind=kind,
                            signal=signal, actions=actions)
            sample = family.instrument.randrange(2)
            replies = {}
            for action in actions:
                matches = action[field] == signal
                sufficient = not matches if kind in {"copy", "revoke"} else matches
                replies[action["id"]] = sample if sufficient else None
            family.add("main", kind, pair, snapshot, dict(replies=replies))
