import json
import subprocess


def read(path):
    return subprocess.check_output(["git", "show", "3a726c1:" + path]).decode("utf8")

from io import BytesIO
from zipfile import ZipFile, ZipInfo


plan = json.loads(read("examples/plan.json"))
claims = {c["id"] for c in plan if c["kind"] == "claim"}
excluded = {(p["id"], o["id"]): set(o["excludes"])
            for p in plan if p["kind"] == "experiment" for o in p["outcomes"]}
pairs = [(a, b) for a in excluded for b in excluded if a[0] != b[0]]


def build(deep):
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        for path, removed in excluded.items():
            current = claims - removed
            if not deep:
                archive.writestr(ZipInfo("/".join(path)), "\n".join(sorted(current)))
            if deep:
                for other, drop in excluded.items():
                    if path[0] != other[0]:
                        archive.writestr(ZipInfo("/".join(path + other)),
                                         "\n".join(sorted(current - drop)))
    return buf


def check(deep):
    buf = build(deep)
    reads = wrong = empty = 0
    with ZipFile(buf) as archive:
        for a, b in pairs:
            answer = claims.copy()
            for path in ([a + b] if deep else [a, b]):
                answer &= set(archive.read("/".join(path)).decode().splitlines())
                reads += 1
            empty += not answer
            wrong += answer != claims - (excluded[a] | excluded[b])
    return dict(bytes=len(buf.getvalue()), reads=reads, wrong=wrong, empty=empty)


print(json.dumps(dict(flat=check(False), tree=check(True), pairs=len(pairs))))
