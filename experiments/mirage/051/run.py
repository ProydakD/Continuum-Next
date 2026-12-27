import ast
import json
import subprocess

source = subprocess.check_output(["git", "show", "3a726c1:continuum_next/mcp_server.py"])
tools = {f.name: tuple(a.arg for a in f.args.args + f.args.kwonlyargs)
         for f in ast.walk(ast.parse(source))
         if isinstance(f, ast.FunctionDef) and f.name.startswith("continuum_")}

from collections import Counter
from itertools import combinations

freq = Counter(a for args in tools.values() for a in args)
pairs = [set(a) ^ set(b) for a, b in combinations(tools.values(), 2)]
pins = []
for _ in range(min(8, len(freq))):
    active = [p for p in pairs if len(p.intersection(pins)) < 3]
    pins.append(min(sorted(freq.keys() - set(pins)), key=lambda a: -sum(a in p for p in active)))


def measure(layout):
    shapes = {t: set(args).intersection(layout) for t, args in tools.items()}
    margins = [min(len(a ^ b) for v, b in shapes.items() if u != v) for u, a in shapes.items()]
    return dict(unique=sum(m > 0 for m in margins), robust=sum(m >= 3 for m in margins))


common = sorted(freq, key=lambda a: (-freq[a], a))[:8]
print(json.dumps(dict(size=len(tools), parameters=len(freq), pins=pins, greedy=measure(pins),
                      frequent=measure(common), full=measure(freq))))
