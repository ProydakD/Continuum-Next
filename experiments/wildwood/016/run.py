"""Наследование статического свидетельства о локальных return."""
import ast
from collections import Counter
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


def snapshot(revision, *paths):
    records = git("ls-tree", "-r", revision, "--", *paths).splitlines()
    files = {path: header.split()[-1] for header, path in (line.split("\t", 1) for line in records)
             if path.endswith(".py")}
    content = dict(blobs(set(files.values())))
    return {path: content[oid] for path, oid in files.items()}


def functions(source):
    return {f.name: f for f in ast.parse(source).body
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}


def calls(function):
    return {n.func.id for n in ast.walk(function)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}


def answers(defs):
    # Независимый от построения сертификатов оракул: распространение до неподвижной точки.
    values = {name: {c.value for r in ast.walk(node) if isinstance(r, ast.Return)
                     for c in ast.walk(r) if isinstance(c, ast.Constant) and isinstance(c.value, str)}
              for name, node in defs.items()}
    links = [(name, callee) for name, node in defs.items() for callee in calls(node) if callee in defs]
    while True:
        size = sum(map(len, values.values()))
        for name, callee in links:
            values[name].update(values[callee])
        if size == sum(map(len, values.values())):
            return values


def witnesses(root, defs):
    seen, todo = set(), [root]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            if name in defs:
                todo.extend(calls(defs[name]))
    return seen


past = snapshot("f1850a7", "continuum_next")
future = snapshot(BASE, "continuum_next")
scores = {"all": Counter(), "nonempty": Counter()}
examples = []
files = 0
for path, source in past.items():
    if future.get(path) == source:
        continue
    files += 1
    old, new = functions(source), functions(future.get(path, ""))
    old_facts, oracle = answers(old), answers(new)
    old_nodes = {k: ast.dump(v) for k, v in old.items()}
    new_nodes = {k: ast.dump(v) for k, v in new.items()}
    for root, fact in old_facts.items():
        certificate = witnesses(root, old)
        allow = {"file": source == future.get(path),
                 "root": old_nodes[root] == new_nodes.get(root),
                 "closure": all(old_nodes.get(k) == new_nodes.get(k) for k in certificate)}
        valid = oracle.get(root) == fact
        if not valid and allow["root"]:
            examples.append(path + ":" + root)
        for group, row in scores.items():
            if group == "nonempty" and not fact:
                continue
            row["n"] += 1
            row["changed"] += not valid
            for key, accepted in allow.items():
                row[key + "_stale"] += accepted and not valid
                row[key + "_useful"] += accepted and valid
print(json.dumps({"scores": scores, "files": files, "examples": sorted(examples)[:5]}))
