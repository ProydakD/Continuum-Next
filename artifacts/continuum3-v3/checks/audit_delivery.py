"""Единая офлайн-сверка поставки. Не продолжает прерванные серии и не вызывает транспорт."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
ROOT = BASE.parents[1]
SEAL = BASE / "delivery.json"
MODULE = "experiments.continuum3_v3"
EXP = ROOT / "experiments/continuum3_v3"


def require(condition, label):
    if not condition:
        raise ValueError(label)


def file_sha(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def inventory():
    files = [p for folder in (BASE, EXP) for p in folder.rglob("*")
             if p.is_file() and p != SEAL and "__pycache__" not in p.parts]
    return {p.relative_to(ROOT).as_posix(): file_sha(p) for p in sorted(files)}


def verify_files():
    expected = read(SEAL)["files"]
    observed = inventory()
    changed = [p for p in expected if expected[p] != observed.get(p)]
    require(not changed, f"missing or changed: {changed[:5]}")
    for name, hexdigest in read(BASE / "preflight-final.json")["sha256"].items():
        require(file_sha(BASE / name) == hexdigest, f"preflight mismatch: {name}")
    require(file_sha(BASE / "authors.zip") == read(BASE / "authors.json")["archive"], "author archive")
    with ZipFile(BASE / "authors.zip") as archive:
        for author in ("p1", "p2"):
            file = author + "/solution.py"
            require(archive.read(file) == (EXP / file).read_bytes(), "author implementation")
    with ZipFile(BASE / "source-32.zip") as snapshot:
        for name in snapshot.namelist():
            require(snapshot.read(name) == (ROOT / name).read_bytes(), "published snapshot: " + name)
    require(read(BASE / "preflight-final.json")["status"]["complete"] == 0, "pre-existing final attempts")
    require(read(BASE / "final/plan.json")["prior"] == read(BASE / "clearance-32.json"), "wrong admission")
    return dict(pinned=len(expected), extras=sorted(set(observed)-set(expected)))


def execute(label, args, expected=None):
    start = time.monotonic()
    p = subprocess.run([sys.executable, "-E", "-B", "-X", "utf8", *args], cwd=ROOT, capture_output=True)
    require(p.returncode == 0, f"{label}: {p.stderr.decode('utf-8', 'replace')[-700:]}")
    data = json.loads(p.stdout)
    if expected is not None:
        require(expected == data, label + ": recorded data changed")
    print(f"{label}: OK ({time.monotonic()-start:.1f} s)", flush=True)
    return data


def complete(jobs):
    count = 0

    def audit(label, args, expected=None):
        nonlocal count
        v = execute(label, args, expected)
        count += 1
        return v

    def check(label, *args):
        return audit(label, ["-I", "-S", str(HERE / (label + ".py")), *args])

    for old in ("smoke", "open", "selection", "acceptance", "check", "estimate", "pilot"):
        data = audit("archive/" + old, ["-I", "-S", str(HERE / "frozen.py"), old, "--jobs", str(jobs)],
                     read(BASE / "pilot/audited.json") if old == "pilot" else None)
        if old in ("open", "selection", "smoke"):
            require(data["sha256"] == file_sha(BASE / old / "result.json"), "wrong archive result")
    check("revision-e2/bridge", "verify")
    audit("model arithmetic", ["-I", "-S", str(HERE / "replay_model.py")], read(HERE / "model-and-inputs.json"))
    audit("first probe, offline", ["-I", str(HERE / "next_probe.py"), "check", str(HERE / "next-probe.json.gz")])
    for op, directory in (("acceptance", HERE / "revision-e2"), ("audit", BASE / "final"), ("joint", BASE / "final")):
        result = audit(op, ["-m", MODULE, op, str(directory), "--jobs", str(jobs)])
        if op == "audit":
            require(result["verified"] == result["assigned"] == 72, "final incomplete")
    check("check_joint")
    for group in ("open", "selection", "final"):
        for script in ("recount_all", "dependency", "detail"):
            check(script, group)
    check("tables", "final")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 5))
    args = parser.parse_args()
    info = verify_files()
    checks = complete(args.jobs) if args.full else 0
    require(verify_files() == info, "delivery changed during audit")
    print(json.dumps(dict(**info, checked=checks, api_calls=0)))
