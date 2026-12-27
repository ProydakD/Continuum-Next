import json

from continuum_next.ledger import Ledger


def claim(name, parents="", alternatives=""):
    return dict(kind="claim", id=name, text=name, requires=list(parents),
                alternatives=list(alternatives))


def witness(name, key, against=False):
    return dict(kind="evidence", id=key, text=key, source="bench:" + key, claim=name,
                stance="contradicts" if against else "supports")


def exit_role(key):
    return dict(kind="withdraw", target=key, reason="retired")


def play(*scenes):
    ledger = Ledger()
    for rev, entries in enumerate(scenes, 1):
        if entries:
            ledger.publish(entries, "player", rev)
    return {name: row["state"] for name, row in ledger.assess().items()}


def loss(graph, backups, actor):
    scene = [claim(name, parents) for name, parents in graph.items()]
    scene.extend(witness(name, "e" + name) for name in graph)
    scene.extend(witness(name, "f" + name) for name in backups)
    states = play(scene, [exit_role("e" + actor)])
    return sum(state != "supported" for state in states.values())


def estimate(graph, backups, actor, recursive, spare):
    if spare and actor in backups:
        return 0
    affected = {actor}
    for name, parents in graph.items():
        if set(parents) & (affected if recursive else {actor}):
            affected.add(name)
    return len(affected)


if __name__ == "__main__":
    training = [(dict(a="", b="a", c="b"), "", "a"), (dict(r=""), "r", "r")]
    fits = [(deep, spare) for deep in (False, True) for spare in (False, True)
            if all(estimate(*case, deep, spare) == loss(*case) for case in training)]
    exam = [dict(p="", q="p", r="p", s="", t="s", u="t", v="u"),
            dict(m="", n="m", o="m", p="m", w="", x="w", y="w", z="xy")]
    scores = {}
    for model in [(False, False), (False, True), (True, False), *fits]:
        hits = 0
        stopped = []
        for graph in exam:
            for backups in ("", next(iter(graph)), list(graph)[-4]):
                choice = max(graph, key=lambda a: estimate(graph, backups, a, *model))
                stopped.append(loss(graph, backups, choice))
                hits += stopped[-1] == max(loss(graph, backups, a) for a in graph)
        scores[str(model)] = dict(optimal=hits, stopped=stopped)
    print(json.dumps(dict(fits=fits, scores=scores)))
