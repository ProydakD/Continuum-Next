import ast
import json
import subprocess

source = subprocess.check_output(["git", "show", "3a726c1:continuum_next/mcp_server.py"])
tools = {f.name: tuple(a.arg for a in f.args.args + f.args.kwonlyargs)
         for f in ast.walk(ast.parse(source))
         if isinstance(f, ast.FunctionDef) and f.name.startswith("continuum_")}

from itertools import combinations


def cost(blocks):
    return sum(len(rows) + len(cols) + 1 for rows, cols in blocks)


def tile(rows):
    cells = {(r, c) for r, cols in rows.items() for c in cols}
    pending = cells.copy()
    blocks = []
    while pending:
        by_row = {r: {c for i, c in pending if i == r} for r in rows}
        candidates = set(map(frozenset, by_row.values()))
        candidates.update(frozenset(a & b) for a, b in combinations(by_row.values(), 2))
        candidates.update(frozenset([c]) for _, c in pending)
        choices = []
        for cols in candidates:
            if cols:
                group = sorted(i for i, fields in by_row.items() if cols <= fields)
                price = len(group) + len(cols) + 1
                choices.append((len(group) * len(cols) / price, group, sorted(cols)))
        _, group, fields = max(choices)
        blocks.append((group, fields))
        pending.difference_update((r, c) for r in group for c in fields)
    restored = [(r, c) for group, fields in blocks for r in group for c in fields]
    return dict(cells=len(cells), exact=set(restored) == cells and len(restored) == len(cells),
                price=cost(blocks), blocks=len(blocks), row=len(cells) + 2 * len({r for r, _ in cells}),
                column=len(cells) + 2 * len({c for _, c in cells}))


print(json.dumps(dict(real=tile(tools), diagonal=tile({i: [i] for i in range(len(tools))}))))
