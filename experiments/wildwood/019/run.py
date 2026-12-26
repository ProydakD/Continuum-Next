"""Датировка пар документов без меток времени."""
import ast
from collections import Counter, defaultdict
from itertools import combinations
import json
import subprocess

BASE = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"


def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf-8")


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


def snapshots():
    raw = git("log", "--first-parent", "--diff-merges=first-parent", "--reverse",
              "--no-renames", "--format=!%H", "--raw", "--no-abbrev", BASE, "--", "continuum_next")
    state, seen = {}, set()
    for record in raw.split("!")[1:]:
        rev, *lines = record.splitlines()
        for line in filter(None, lines):
            header, name = line.split("\t", 1)
            if name.endswith(".py"):
                new = header.split()[3]
                if int(new, 16):
                    state[name] = new
                else:
                    state.pop(name)
        key = tuple(sorted(state.items()))
        if key not in seen:
            yield rev, state.copy()
            seen.add(key)


def extracts(source):
    return {f.name: ast.dump(f) for f in ast.parse(source).body
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}


states = list(snapshots())
definitions = {oid: extracts(text) for oid, text in blobs({h for _, state in states for h in state.values()})}
index, versions = defaultdict(set), defaultdict(list)
samples = []
for step, (_, state) in enumerate(states):
    selected = []
    for path, oid in sorted(state.items()):
        defs = definitions[oid]
        if path.endswith("/__init__.py") or not defs:
            continue
        for name, body in defs.items():
            index[path, name, body].add(step)
            versions[path, name].append(body)
        first = min(defs)
        selected.append((path, first, defs[first]))
    samples.append(selected)

counts = Counter()
recovered_in = set()
for step, pair_pool in enumerate(samples):
    for left, right in combinations(pair_pool, 2):
        a, b = index[left], index[right]
        compatible = a & b
        counts["genuine"] += 1
        counts["false_exclusions"] += step not in compatible
        counts["single_exact"] += min(len(a), len(b)) == 1
        counts["joint_exact"] += len(compatible) == 1
        if min(len(a), len(b)) > 1 and len(compatible) == 1:
            counts["extra"] += 1
            recovered_in.add(step)
        path, name, body = right
        alien = next((v for v in reversed(versions[path, name]) if v != body), None)
        if alien is not None:
            counts["mixed"] += 1
            counts["incompatible"] += not (a & index[path, name, alien])
print(json.dumps({"states": len(states), "gains_in_states": len(recovered_in), "counts": counts}))
