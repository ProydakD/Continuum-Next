"""Прогноз спроса на ещё не упоминавшиеся поля по форме записи."""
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


def strings(tree):
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def vocabulary(rev):
    return set().union(*(strings(ast.parse(s)) for s in snapshot(rev, "tests").values()))


def records(source):
    for ret in ast.walk(ast.parse(source)):
        if isinstance(ret, ast.Return):
            for d in ast.walk(ret):
                if isinstance(d, ast.Dict):
                    yield {k.value for k in d.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}


known = vocabulary("f1850a7")
candidates, predicted = Counter(), set()
for text in snapshot("f1850a7", "continuum_next").values():
    for keys in records(text):
        candidates.update(keys - known)
        if keys & known:
            predicted.update(keys - known)
n = len(predicted)
frequent = set(sorted(candidates, key=lambda k: (-candidates[k], k))[:n])
future = vocabulary(BASE)
demand = candidates.keys() & future
print(json.dumps({"candidates": len(candidates), "predicted": n, "demand": len(demand),
                  "neighbor_hits": len(predicted & demand), "frequency_hits": len(frequent & demand),
                  "overlap": len(predicted & frequent),
                  "random_expected": round(n * len(demand) / len(candidates), 3)}))
