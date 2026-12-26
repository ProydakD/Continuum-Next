"""Перенос таблиц проводимости с игрушечного стенда на чужой DAG."""
import ast
from functools import reduce
from itertools import combinations, product
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_applicability import proof
from continuum_next.ledger import Ledger
from continuum_next.selection import select_claims


def topology():
    selected = {}
    visiting = set()

    def visit(name):
        path = Path("continuum_next", name + ".py")
        if name in visiting or name in selected or not path.is_file():
            return
        visiting.add(name)
        parents = []
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                for base in [node.module] if node.module else [a.name for a in node.names]:
                    visit(base)
                    if base in selected and base not in parents:
                        parents.append(base)
        selected[name] = parents

    for start in ("selection", "planning", "recheck"):
        visit(start)
    return dict(list(selected.items())[:12])


def conductivity(edges):
    reachable = {"low"}
    for a, b, closed in edges:
        if closed and a in reachable:
            reachable.add(b)
    return "high" in reachable


series, parallel = {}, {}
for a, b in product((False, True), repeat=2):
    series[a, b] = conductivity([("low", "tap", a), ("tap", "high", b)])
    parallel[a, b] = conductivity([("low", "high", a), ("low", "high", b)])


def measure(stress):
    records = differences = bad_baseline = saved = 0
    for failures in (1, 2):
        for removed in combinations(sources, failures):
            entries = []
            for name, needs in graph.items():
                entries.append(dict(kind="claim", id=name, text=name, requires=needs))
                for label in (name + "0", name + "1"):
                    condition = "stage" if stress and label.endswith("1") else "prod"
                    entries.append(proof(label, name, condition))
            ledger = Ledger()
            ledger.publish(entries, "tech", 2)
            ledger.publish([dict(kind="withdraw", target=x, reason="retired") for x in removed], "tech", 3)
            packet = ledger.packet(dict(workspace="lab", id="graph", revision=3, head="seed", version="v1"))
            truth = {r["id"] for r in select_claims(packet, list(graph), conditions="prod")["included"]}
            predictions = []
            for gate in (parallel, series):
                computed = {}
                for name, needs in graph.items():
                    power = gate[name + "0" not in removed, name + "1" not in removed]
                    computed[name] = reduce(lambda x, y: series[x, y], (computed[k] for k in needs), power)
                predictions.append({k for k in computed if computed[k]})
            mixed, simple = predictions
            records += len(graph)
            differences += len(mixed ^ truth)
            bad_baseline += len(simple ^ truth)
            saved += len((mixed - simple) & truth)
    return dict(records=records, errors=differences, mandatory_errors=bad_baseline, saved=saved)


graph = topology()
sources = [key + suffix for key in graph for suffix in "01"]
print(json.dumps(dict(graph=graph, pure=measure(False), stress=measure(True))))
