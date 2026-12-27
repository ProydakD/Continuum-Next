import json
import ast
from pathlib import Path


root = Path(__file__).resolve().parents[3]
sources = sorted((root / "continuum_next").glob("*.py"))
pages = [f.stem for f in sources]


def route(file):
    seen = []
    tree = ast.parse(file.read_text(encoding="utf-8-sig"))
    for node in sorted(ast.walk(tree), key=lambda n: getattr(n, "lineno", 0)):
        modules = []
        if isinstance(node, ast.ImportFrom):
            if node.module == "continuum_next" or (node.level and not node.module and file in sources):
                modules = [a.name for a in node.names]
            elif node.module and node.module.startswith("continuum_next."):
                modules = [node.module.split(".")[1]]
            elif node.level and file in sources:
                modules = [node.module]
        elif isinstance(node, ast.Import):
            modules = [a.name.split(".")[1] for a in node.names if a.name.startswith("continuum_next.")]
        for name in modules:
            if name in pages and name not in seen:
                seen.append(name)
    return seen


peers = {name: set() for name in pages}
for f in sources:
    for m in route(f):
        peers[f.stem].add(m)
        peers[m].add(f.stem)

atlas = []
while len(atlas) < len(pages):
    choices = set(pages) - set(atlas)
    nearby = peers[atlas[-1]] & choices if atlas else set()
    atlas.append(min(nearby or choices, key=lambda x: (-len(peers[x] & choices), x)))

old, new = [], []
for test in sorted((root / "tests").rglob("test_*.py")):
    steps = route(test)
    for a, b in zip(steps, steps[1:]):
        old.append(abs(pages.index(a) - pages.index(b)))
        new.append(abs(atlas.index(a) - atlas.index(b)))

print(json.dumps(dict(pages=len(pages), edges=sum(map(len, peers.values())) // 2,
                      jumps=len(old), alphabet=sum(old), atlas=sum(new),
                      worse=sum(x < y for x, y in zip(old, new)))))
