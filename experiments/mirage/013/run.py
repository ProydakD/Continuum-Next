from itertools import combinations
import ast
import json
import subprocess

source = subprocess.check_output(["git", "show", "3a726c1:continuum_next/mcp_server.py"])
tree = ast.parse(source.decode("utf8"))


def layouts(n):
    for fields in combinations(range(n * 2), n):
        notes = [x for x in range(n * 2) if x not in fields]
        if all(a < b for a, b in zip(fields, notes)):
            gap = max(b - a - 1 for a, b in zip(fields, notes))
            extra = fields[-1] + 1 - n
            yield extra, gap, "".join("F" if i in fields else "N" for i in range(2 * n))


results = {}
for node in tree.body:
    if isinstance(node, ast.ClassDef) and node.name in ("Claim", "Evidence"):
        names = [f.target.id for f in node.body if isinstance(f, ast.AnnAssign)]
        n = len(names)
        choices = list(layouts(n))
        best = min(choices, key=lambda x: (max(x[:2]), x[0]))
        weighted = min(choices, key=lambda x: max(10 * x[0], x[1]))
        extremes = [x for x in choices if x[2] in ("F" * n + "N" * n, "FN" * n)]
        results[node.name] = dict(names=names, layouts=len(choices), minimax=best,
                                  expert_x10=weighted, controls=extremes)
print(json.dumps(results))
