import json
from itertools import combinations

from continuum_next.applicability import evaluate


def packet(graph, instruments):
    claims = [dict(id=c, state="supported", requires=list(parents))
              for c, parents in graph.items()]
    evidence = [dict(id=f"{c}.{i}", claim=c, source=src, version="r1",
                     stance="supports", conditions="bench", withdrawal=None)
                for c in graph for i, src in enumerate(instruments[c])]
    return dict(task=dict(version="v1", complete_basis=True), claims=claims, evidence=evidence)


def read(src, version="r1", env="bench"):
    return dict(source=src, state="measured", observed=dict(version=version), conditions=env)


def ready(log, signals, goal="T", **options):
    return evaluate(log, signals=signals, strict=True, **options)[goal]["usable"]


def minimal(pool, succeeds):
    found = []
    for n in range(len(pool) + 1):
        for group in combinations(sorted(pool), n):
            if not any(set(w) <= set(group) for w in found) and succeeds(group):
                found.append(group)
    return found


sensors = {"A": ["scale", "laser"], "B": ["clock"], "T": ["suite"], "X": ["noise"]}
sessions = [packet({"A": "", "X": ""}, sensors), packet({"B": "", "T": "B"}, sensors)]
pool = sorted({e["source"] for log in sessions for e in log["evidence"]})
target = packet({"A": "", "B": "", "X": "", "T": "AB"}, sensors)


def ask(group):
    return ready(target, list(map(read, group)))


if __name__ == "__main__":
    past = [all(r["usable"] for r in evaluate(log, signals=list(map(read, pool))).values())
            for log in sessions]
    queries = minimal(pool, ask)
    print(json.dumps(dict(past=past, full=len(pool), queries=queries, replay=list(map(ask, queries)))))
