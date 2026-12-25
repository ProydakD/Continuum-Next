"""Проверки V2; запуск только в отдельном каталоге, без доступа к сети."""
from collections import Counter
import hashlib
import importlib
import json
import os
from pathlib import Path
import platform
import sys
import time

PIN = "4034ab883bf86f384cff6ab453f98103f190ba5fe90b4b1a313b28c28ad4edab"
BLIND = "7800f0ae77a0de0d0190e73b182b62013d78289cc0d3963067a8d3b016d7c891"
ROLE = Path(__file__).resolve().parent
T = ROLE.parents[1]
ROOT = Path(sys.argv[1]).resolve()
W = ROOT.parent
F = W / "final"
H = W / "private/final"
SRC = ROOT / "seal1"
assert ROOT.name == "review-v2" and SRC.is_dir() and __debug__
os.chdir(SRC)
sys.path[:0] = [str(SRC), str(ROLE)]
os.environ["TIKTOKEN_CACHE_DIR"] = str(W / "token-cache")
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.modules["run"] = sys.modules[__name__]


def read(path):
    return json.loads(path.read_bytes())


def line(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def check(path, expected):
    content = path.read_bytes()
    assert sha(content) == expected, path.name
    return content


def save(path, obj):
    with path.open("xb") as stream:
        stream.write((line(obj) + "\n").encode())


def projects(kind):
    for row in assignments["projects"]:
        if row["direction"] != kind:
            continue
        i = row["index"]
        public = json.loads(check(F / f"inputs/{kind}/{i}.json", row["public"]))
        truth = json.loads(check(H / f"{kind}/{i}.json", row["private"]))
        assert row["project"] == public["project"] and row["family"] == public["family"]
        yield i, public, truth


def trial(kind, i, name):
    base = f"trials/{kind}/{i}"
    done = f"{base}/done.json"
    files = json.loads(check(F / done, blind["anchors"][done]))["files"]
    return check(F / base / name, files[name])


def network_guard(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("offline only")


sys.addaudithook(network_guard)
blind = json.loads(check(T / "data/blind-handoff.json", BLIND))
freeze = read(T / "freeze.json")
lock = json.loads(check(T / "input-freeze.json", blind["input_lock"]))
assert sha((T / "freeze.json").read_bytes()) == lock["freeze"]
raw = check(F / "prereg.json", freeze["prereg_file"])
assert raw == (T / "prereg.json").read_bytes()
assert blind["original"] == lock["prereg"] == freeze["pin"] == sha(raw.strip()) == PIN
prereg = json.loads(raw)
core = json.loads(check(T / "core.json", blind["core"]))
delivery = json.loads(check(T / "delivery/MANIFEST.json", blind["source"]))
for k, v in core["modules"].items():
    check(SRC / k, v)
for k, v in prereg["code"].items():
    path = "experiments/continuum3_v4/" + k
    assert delivery[path] == v
    check(SRC / path, v)
assignments = json.loads(check(F / "assignments.json", lock["assignments_sha256"]))
assert assignments["prereg"] == PIN and read(H / "anchor.json") == lock["anchor"]
assert len({r["project"] for r in assignments["projects"]}) == lock["items"]
assert Counter(r["direction"] for r in assignments["projects"]) == prereg["sizes"]
import continuum_next

assert Path(continuum_next.__file__).resolve().is_relative_to(SRC)
assert continuum_next.__version__ == "2.7.1"
for stage in sys.argv[2:]:
    assert stage in ("I", "II", "III", "IV", "V")
    start = time.monotonic()
    out = ROOT / stage
    out.mkdir(exist_ok=False)
    print("start", stage, flush=True)
    with (out / "evidence.jsonl").open("xb") as log:
        def emit(obj):
            log.write((line(obj) + "\n").encode())
        results = importlib.import_module("probe_" + stage.lower()).run(out, emit)
    report = dict(result=results, log_sha256=sha((out / "evidence.jsonl").read_bytes()),
                  inputs=lock["assignments_sha256"], blind=BLIND, pin=PIN, stage=stage,
                  modules=len(core["modules"]), research_files=len(prereg["code"]),
                  python=platform.python_version(), version=continuum_next.__version__)
    save(out / "summary.json", report)
    print(line(report), flush=True)
    print("elapsed", round(time.monotonic() - start, 3), flush=True)
