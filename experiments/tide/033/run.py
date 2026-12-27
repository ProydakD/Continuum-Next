import argparse
import ast
import json
from collections import defaultdict
from pathlib import Path

from continuum_next.cli import parser


def parallel():
    commands = next(a.choices for a in parser()._actions if isinstance(a, argparse._SubParsersAction))
    cli = {k.replace("-", "_"): {a.dest for a in p._actions if a.dest != "help"}
           for k, p in commands.items()}
    tree = ast.parse(Path("continuum_next/mcp_server.py").read_text("utf-8"))
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and fn.name.startswith("continuum_"):
            name = fn.name.removeprefix("continuum_")
            if name in cli:
                yield name, cli[name], {a.arg for a in fn.args.args + fn.args.kwonlyargs}


def trial():
    rows = list(parallel())
    good, bad = [], []
    for held, left, right in rows:
        pairs = defaultdict(set)
        for name, a, b in rows:
            if name != held and len(a - b) == len(b - a) == 1:
                pairs[next(iter(a - b))].update(b - a)
        for k in sorted(left - right):
            if len(pairs[k]) == 1:
                candidate = next(iter(pairs[k]))
                (good if candidate in right - left else bad).append((held, k, candidate))
    print(json.dumps(dict(commands=len(rows), exact=sum(len(a & b) for _, a, b in rows),
                          added=good, misses=bad)))


if __name__ == "__main__":
    trial()
