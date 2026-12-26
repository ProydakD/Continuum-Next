"""Сбор первичных журналов в новом каталоге, без доступа участника к судье."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from time import perf_counter_ns as tick

from ..memory import load_store, provenance
from ..oracle.retrieval import certificate
from ..worlds import closed_families, generate
from .cases import SLICES, assignments, grids, schedule
from .selection import digest, exhaustive, pack


def utc():
    return datetime.now(timezone.utc).isoformat()


def write(path, obj):
    with path.open("xb") as file:
        file.write(pack(obj) + b"\n")


def append(path, *objects):
    with path.open("ab") as file:
        for obj in objects:
            file.write(pack(obj) + b"\n")


def lines(path):
    with path.open("rb") as file:
        for line in file:
            yield json.loads(line)


def code():
    base = Path(__file__).resolve().parents[1]
    files = [*base.glob("retrieval/*.py"), base / "worlds/__init__.py",
             base / "worlds/history.py", base / "memory/wheel.py",
             base / "oracle/retrieval.py", base / "oracle/encoding.py",
             base / "sql/index.py", base / "sql/storage.py"]
    return {f.relative_to(base).as_posix(): sha256(f.read_bytes()).hexdigest() for f in files}


def proof_for(events, case):
    if case["delta"]:
        events = [case["delta"] if row["id"] == case["delta"]["id"] else row for row in events]
    q = case["query"]
    proof = certificate(events, q)
    if bool(proof["solutions"]) != (case["panel"] == "main"):
        raise ValueError("unbalanced panel")
    fits = any(len(group) <= 8 and len(pack([proof["records"][k] for k in group])) <= 4096
               for group in proof["solutions"])
    if fits != (case["panel"] == "main" and case["transform"] != "overflow"):
        raise ValueError("unexpected packing bound")
    if len(events) == 256 and exhaustive(events, q) != proof["solutions"]:
        raise ValueError("exhaustive mismatch")
    return dict(case=case["case"], visible_hash=case["visible_hash"], fits=fits,
                exhaustive=len(events) == 256, proof=proof)


def worker(job, folder):
    start = tick()
    proc = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m",
                           "experiments.continuum3_v6.retrieval.worker", str(folder)],
                          input=pack(job), capture_output=True)
    metadata = dict(rc=proc.returncode, process_ns=tick()-start, mode=job["mode"])
    if proc.returncode:
        # Полный traceback остаётся в stderr запуска, в очищенных данных — только отпечаток.
        sys.stderr.buffer.write(proc.stderr)
        return dict(outputs=[], profile=dict(stderr_sha256=sha256(proc.stderr).hexdigest(), **metadata))
    result = json.loads(proc.stdout)
    result["profile"].update(metadata)
    return result


def perform(out, cases, storage, folder, wheel):
    first = cases[0]
    meta = {k: first[k] for k in ("project", "size", "transform", "base_hash", "split")}
    groups, roster = schedule(cases, storage)
    job = dict(mode="build", groups=groups, storage=storage, wheel=wheel)
    result = worker(job, folder)
    profile = result["profile"]
    print(utc(), meta["project"], meta["size"], meta["transform"], storage,
          profile["rc"], profile["process_ns"], flush=True)
    if not profile["rc"] and len(result["outputs"]) != len(roster):
        raise ValueError("worker cardinality")
    observed = []
    for pos, entry in enumerate(roster):
        ans = (result["outputs"][pos] if not profile["rc"] else
               dict(result=dict(status="error", exception="process"), ids=[], cost={}, stable=False))
        observed.append({**entry, **ans})
    append(out / "events.jsonl", *observed)
    append(out / "profiles.jsonl", dict(storage=storage, **meta, **profile))
    if first["transform"] != "base" or profile["rc"]:
        return
    variants = ["shared"] if storage == "full" else ["exact", "hybrid"]
    tests = [(case["case"], case["query"], variant) for case in cases if case["panel"] == "main"
             for variant in variants]
    job = dict(mode="restart", storage=storage, wheel=wheel, reads=[[q, v] for _, q, v in tests])
    result = worker(job, folder)
    profile = result["profile"]
    if not profile["rc"] and len(result["outputs"]) != len(tests)*2:
        raise ValueError("restart cardinality")
    append(out / "profiles.jsonl", dict(storage=storage, **meta, **profile,
                                      tests=[[c, v] for c, _, v in tests], repeat=result["outputs"]))


def collect(out, *, wheel, dev=1, check=1, final=0, nonce=None, reference=None, smoke=False):
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(out)
    out.mkdir(parents=True, exist_ok=True)
    origin = provenance(wheel)
    if final and (not wheel or reference not in ("EXACT", "HYBRID") or not nonce or smoke):
        raise ValueError("final requires admitted wheel, frozen reference and private seed")
    if wheel and origin["version"] != "2.7.3":
        raise ValueError("explicit wheel must be 2.7.3")
    if not final and (dev < 1 or check < 1):
        raise ValueError("pilot requires dev and check")
    slices = (256,) if smoke else SLICES
    manifest = dict(protocol="continuum.transfer/6", start=utc(), version=sys.version,
                    sqlite=sqlite3.sqlite_version, core=origin, code=code(), slices=slices,
                    import_path=Path(load_store(wheel).__file__).as_posix().split(origin["filename"])[-1],
                    mode="final" if final else "smoke" if smoke else "pilot", reference=reference,
                    nonce_sha256=sha256(nonce).hexdigest() if nonce else None)
    if wheel:
        wheel = str(Path(wheel).resolve(strict=True))
    write(out / "manifest.json", manifest)

    def families():
        if final:
            for i, tasks in enumerate(closed_families("V", final, nonce=nonce)):
                yield "final", i, tasks
        else:
            for split, count in (("dev", dev), ("check", check)):
                for i in range(count):
                    yield split, i, generate("V", split, i)

    projects = []
    for split, i, tasks in families():
        if split != "dev":
            projects.append(tasks[0]["project"])
        for _, cases in grids(tasks, split, i, slices):
            append(out / "cases.jsonl", *cases)
            append(out / "assignments.jsonl", *(a for c in cases for a in assignments(c)))
    if len(projects) != len(set(projects)):
        raise ValueError("duplicate projects")
    if not smoke:
        write(out / "roster.json", {"V": projects})
    inputs = {n: sha256((out / n).read_bytes()).hexdigest() for n in ("cases.jsonl", "assignments.jsonl")}
    write(out / "freeze.json", dict(utc=utc(), inputs=inputs))
    frozen = iter(lines(out / "cases.jsonl"))
    for split, i, tasks in families():
        for rows, cases in grids(tasks, split, i, slices):
            if cases != [next(frozen) for _ in cases]:
                raise ValueError("changed workload after assignment")
            with tempfile.TemporaryDirectory(dir=out) as folder:
                folder = Path(folder)
                (folder / "events.json").write_bytes(pack(rows))
                for storage in cases[0]["order"]:
                    perform(out, cases, storage, folder, wheel)
            append(out / "proofs.jsonl", *(proof_for(rows, c) for c in cases))
    if next(frozen, None) is not None or code() != manifest["code"]:
        raise ValueError("workload or code drift")
    write(out / "complete.json", dict(utc=utc(), projects=projects))
