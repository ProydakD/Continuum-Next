"""Новые тестовые импорты как указатель на следующего поставщика."""
import ast
import json
import subprocess

BASE = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"


def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf-8")


def graph():
    parents, generations, ancestors = {}, {}, {}
    for line in git("rev-list", "--topo-order", "--reverse", "--parents", BASE).splitlines():
        rev, *previous = line.split()
        parents[rev] = previous
        generations[rev] = 1 + max((generations[p] for p in previous), default=0)
        ancestors[rev] = set(previous).union(*(ancestors[p] for p in previous))
    order = sorted(parents, key=lambda rev: (generations[rev], rev))
    return order, parents, ancestors


def diffs(*paths):
    raw = git("log", "--no-merges", "--no-renames", "--format=!%H",
              "--raw", "--no-abbrev", BASE, "--", *paths)
    for record in raw.split("!")[1:]:
        revision, *lines = record.splitlines()
        files = {}
        for line in filter(None, lines):
            header, name = line.split("\t", 1)
            if name.endswith(".py"):
                files[name] = tuple(header.split()[2:4])
        yield revision, files


def blobs(ids):
    request = "".join(f"{oid}\n" for oid in sorted(ids) if int(oid, 16))
    packet = subprocess.check_output(["git", "cat-file", "--batch"], input=request.encode())
    pos = 0
    yield "0" * 40, ""
    while pos < len(packet):
        end = packet.index(b"\n", pos)
        oid, kind, size = packet[pos:end].split()
        assert kind == b"blob"
        pos = end + 1 + int(size)
        yield oid.decode(), packet[end + 1:pos].decode("utf-8-sig")
        pos += 1


def imports(source):
    return {node.module.replace(".", "/") + ".py" for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.ImportFrom) and node.level == 0
            and node.module and node.module.startswith("continuum_next.")}


order, parents, ancestors = graph()
patches = dict(diffs("continuum_next", "tests"))
providers = {r: {p for p in paths if p.startswith("continuum_next/")
                 and p != "continuum_next/__init__.py"} for r, paths in patches.items()}
tests = {r: [pair for p, pair in paths.items() if p.startswith("tests/")]
         for r, paths in patches.items()}
ids = {oid for pairs in tests.values() for pair in pairs for oid in pair}
references = {oid: imports(text) for oid, text in blobs(ids)}


def predict(rev):
    introduced = set()
    for old, new in tests.get(rev, []):
        introduced.update(references[new] - references[old])
    own = providers.get(rev, set())
    shadow = introduced - own
    if not shadow:
        return {}
    recent = {}
    for ancestor in reversed(order):
        if ancestor in ancestors[rev]:
            for path in sorted(providers.get(ancestor, [])):
                recent.setdefault(path, None)
    k = len(shadow)
    return {"shadow": shadow, "other": set([p for p in recent if p not in own][:k]),
            "inertia": set((sorted(own) + [p for p in recent if p not in own])[:k])}


forecasts = {rev: predict(rev) for rev in order}
counts = {key: {"hits": 0, "tickets": 0} for key in ["shadow", "other", "inertia"]}
scored = set()
n = 0
for future in order:
    if not providers.get(future):
        continue
    cursor = future
    while len(parents[cursor]) == 1:
        cursor = parents[cursor][0]
        if len(parents[cursor]) > 1:
            break
        if forecasts[cursor]:
            scored.add(cursor)
            n += 1
            for key, guesses in forecasts[cursor].items():
                counts[key]["hits"] += bool(guesses & providers[future])
                counts[key]["tickets"] += len(guesses)
        if providers.get(cursor):
            break
print(json.dumps({"forecasts": sum(map(bool, forecasts.values())), "origins": len(scored),
                  "edges": n, "scores": counts}))
