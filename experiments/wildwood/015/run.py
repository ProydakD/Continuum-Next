"""Парный естественный контроль: долговечность тестовых ключей."""
from collections import Counter
import json
import re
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


def words(source):
    return Counter(token for _, token in re.findall(r"""(["'])([a-z][a-z0-9_]{2,})\1""", source))


def match(original):
    seen = set().union(*(tokens.keys() for path, tokens in original.items() if path.startswith("tests/")))
    for path, tokens in original.items():
        if not path.startswith("continuum_next/"):
            continue
        pool = tokens.keys() - seen
        for key in sorted(tokens.keys() & seen):
            alternatives = [other for other in pool if tokens[other] == tokens[key]]
            if alternatives:
                other = min(alternatives, key=lambda x: (abs(len(x) - len(key)), x))
                pool.remove(other)
                yield path, key, other


past = {p: words(s) for p, s in snapshot("f1850a7", "continuum_next", "tests").items()}
pairs = list(match(past))
future = {p: words(s) for p, s in snapshot(BASE, "continuum_next").items()}
outcomes, balance = Counter(), Counter()
for path, key, other in pairs:
    tokens = future.get(path, {})
    left, right = int(key in tokens), int(other in tokens)
    outcomes[f"{left}{right}"] += 1
    balance[path] += left - right
print(json.dumps({"pairs": len(pairs), "outcomes": outcomes, "modules": len(balance),
                  "positive": sum(v > 0 for v in balance.values()),
                  "negative": sum(v < 0 for v in balance.values()),
                  "coin_expected": (outcomes["10"] + outcomes["01"]) / 2}))
