import json
from itertools import combinations
from importlib import import_module

api = import_module("experiments.tide.023.run")
claim, witness, play, exit_role = api.claim, api.witness, api.play, api.exit_role


def troupe(names, links):
    return {x: {other for link in links if x in link for other in link if other != x}
            for x in names}


def value(graph, actor):
    scene = [claim(x, alternatives=sorted(y for y in peers if y < x))
             for x, peers in graph.items()]
    scene.extend(witness(x, "e" + x) for x in graph)
    return list(play(scene, [exit_role(actor)]).values()).count("supported")


if __name__ == "__main__":
    pair = troupe("ab", ["ab"])
    triad = troupe("abc", ["ab", "bc"])
    weights = {1: value(pair, "a"), 2: value(triad, "a")}
    edges = list(combinations("pqrst", 2))
    hits = dict(degree=0, learned=0)
    total = 0
    for mask in range(1 << len(edges)):
        graph = troupe("pqrst", [e for i, e in enumerate(edges) if mask & (1 << i)])
        if not all(graph.values()):
            continue
        total += 1
        exact = {actor: value(graph, actor) for actor in graph}
        degree = max(graph, key=lambda x: len(graph[x]))
        learned = max(graph, key=lambda x: sum(weights[min(len(graph[y]), 2)] for y in graph[x]))
        for policy, chosen in [("degree", degree), ("learned", learned)]:
            hits[policy] += exact[chosen] == max(exact.values())
    print(json.dumps(dict(weights=weights, cases=total, optimal=hits)))
