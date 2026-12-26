"""Ориентация впервые встреченной пары по археологии клиентуры."""
import ast
from collections import Counter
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
    result = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [name.name for name in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level <= 1:
            base = ("continuum_next." * node.level + (node.module or "")).rstrip(".")
            modules = [base + "." + name.name for name in node.names] if base == "continuum_next" else [base]
        else:
            continue
        result.update(name.split(".")[1] for name in modules if name.startswith("continuum_next."))
    return result


def score(source, target):
    return int(target > source) + 0.5 * (target == source)


order, parents, ancestors = graph()
patches = {r: {p.split("/")[1][:-3]: pair[1] for p, pair in files.items() if p.count("/") == 1}
           for r, files in diffs("continuum_next")}
links = {oid: imports(text) for oid, text in blobs({h for patch in patches.values() for h in patch.values()})}
changes = {r: {(src, dst) for src, oid in patch.items() for dst in links[oid] if src != dst}
           for r, patch in patches.items()}
depth = {}
scores = Counter()
ties = Counter()
commits = set()
for rev in order:
    depth[rev] = 1 + max((depth[p] for p in parents[rev]), default=0)
    if not changes.get(rev):
        continue
    birth, recent, prior = {}, {}, set()
    for r in order:
        if r not in ancestors[rev]:
            continue
        for name in patches.get(r, {}):
            birth.setdefault(name, depth[r])
            recent[name] = depth[r]
        prior.update(changes.get(r, set()))
    clients = Counter(dst for _, dst in prior)
    for src, dst in changes[rev] - prior:
        if src not in birth or dst not in birth or (dst, src) in prior | changes[rev]:
            continue
        commits.add(rev)
        scores["pairs"] += 1
        for key, pair in {"clients": (clients[src], clients[dst]),
                          "age": (-birth[src], -birth[dst]),
                          "recency": (-recent[src], -recent[dst]),
                          "coin": (0, 0)}.items():
            points = score(*pair)
            scores[key] += points
            ties[key] += points == 0.5
print(json.dumps({"scores": scores, "commits": len(commits), "ties": ties}))
