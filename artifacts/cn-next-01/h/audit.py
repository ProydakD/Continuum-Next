"""Независимый локальный прогон. Не читает эталоны; seal сверяется по байтам."""
from datetime import datetime, UTC
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
PLAN = HERE.parent / "plan.json"
AST = PROJECT / ".work/cn-ast"


def utc():
    return datetime.now(UTC).isoformat()


def sha(b):
    return sha256(b).hexdigest()


def packed(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def save(path, obj):
    with path.open("xb") as file:
        file.write(packed(obj) + b"\n")


def inputs(series):
    assert sha(PLAN.read_bytes()) == "3f9e9291e57735114f76e168e2321a1a2152018440e90a1902a2bc066856f5bd"
    plan = json.loads(PLAN.read_bytes())
    if series.name in plan["split"]["seal_sha256"]:
        seal = (series / "seal.json").read_bytes()
        assert sha(seal) == plan["split"]["seal_sha256"][series.name]
        table = json.loads(seal)
        candidates = set(p.relative_to(series).as_posix() for p in series.rglob("*") if p.is_file())
        assert candidates == set(table) | {"seal.json"}
        for path, digest in table.items():
            assert ".env" not in Path(path).parts and sha((series / path).read_bytes()) == digest
        return sha(seal)
    assert series.name == "panel"
    return sha(packed({p.relative_to(series).as_posix(): sha(p.read_bytes())
                       for parent in ["base", "changes"] for p in (series / parent).rglob("*") if p.is_file()}))


def version(snapshot):
    meta = json.loads(snapshot.with_suffix(".json").read_bytes())
    paths = {f.relative_to(snapshot).as_posix(): sha(f.read_bytes())
             for f in (snapshot / "continuum_next").rglob("*.py")}
    if "manifest_sha256" in meta:
        assert sha(packed(meta["hashes"])) == meta["manifest_sha256"]
        assert sha(packed(paths)) == meta["product_sha256"]
        for path, digest in meta["hashes"].items():
            assert ".env" not in Path(path).parts and sha((snapshot / path).read_bytes()) == digest
        return {k: v for k, v in meta.items() if k != "hashes"}
    plan = json.loads(PLAN.read_bytes())["inputs"]
    assert meta["revision"] == plan[snapshot.name] and meta["tree"] == plan[snapshot.name + "_tree"]
    archive = snapshot.with_suffix(".zip")
    assert sha(archive.read_bytes()) == meta["sha256"]
    with zipfile.ZipFile(archive) as z:
        assert paths == {p: sha(z.read(p)) for p in z.namelist()
                         if p.startswith("continuum_next/") and p.endswith(".py")}
    return dict(revision=meta["revision"], tree=meta["tree"], archive=meta["sha256"],
                product_sha256=sha(packed(paths)))


def stage(snapshot, cwd):
    for src in (snapshot / "continuum_next").rglob("*.py"):
        target = cwd / src.relative_to(snapshot)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
    shutil.copyfile(HERE / "reader.py", cwd / "reader.py")


def run(cwd, args, stdin=None):
    cmd = [sys.executable, "-B", "-X", "utf8", *args]
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "COMSPEC", "PATHEXT"}}
    env.update(PYTHONPATH=str(AST), PYTHONNOUSERSITE="1", HOME=str(cwd), USERPROFILE=str(cwd),
               APPDATA=str(cwd), LOCALAPPDATA=str(cwd), GIT_CONFIG_NOSYSTEM="1")
    t0 = time.perf_counter()
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, input=stdin, encoding="utf-8", capture_output=True, timeout=60)
        try:
            stdout = json.loads(p.stdout)
        except ValueError:
            stdout = p.stdout
        result = dict(exit=p.returncode, stdout=stdout, stderr=p.stderr)
    except subprocess.TimeoutExpired as e:
        result = dict(exit=None, stderr="timeout: " + str(e), stdout=None)
    return dict(command=cmd, ms=round((time.perf_counter() - t0) * 1000, 3), **result)


def summarize(writer, reader, row):
    out = dict(query=row["module"], client=row["id"])
    if reader["exit"] or writer["exit"] or not isinstance(reader["stdout"], dict):
        return {**out, "error": reader["stderr"] or writer["stderr"]}
    src, dst = writer["stdout"], reader["stdout"]
    if not dst["first"]["matches"]:
        return {**out, "error": "no search hit"}
    task_id = src["tasks"][row["id"]]
    claims = dst["first"]["matches"][0]
    prior = src["before"][row["id"]]["matches"][0]
    before = next(c for c in prior["claims"] if c["id"] == "client")
    claim = next(c for c in claims["claims"] if c["id"] == "client")
    refused = dst.get("refused", {}).get("reason")
    persisted = dst["after"]
    h = dst.get("handover")
    return dict(**out, before=before["action"], top=task_id == claims["task_id"],
                next_top=(h.get("task", {}).get("task_id") == task_id if h else None),
                action=claim["action"], reasons=claim["reasons"], refused=refused,
                recorded=persisted["status"] == "done" and "client" in persisted["conclusions"],
                completion=persisted.get("completion"), rev=[prior["revision"], dst["claim"]["revision"],
                                                             persisted["revision"]],
                historical_same=dst["prior"] == dst["at_prior"], failure_atomic=(
                    dst["claim"] == persisted if refused else None))


def main(snapshots, candidate, series, label):
    output = HERE / label
    arms = [candidate] if series.name == "panel" else ["base", "start", candidate]
    started = time.perf_counter()
    manifest = dict(utc=utc(), plan=sha(PLAN.read_bytes()), inputs_sha256=inputs(series),
                    changes=[p.name for p in sorted((series / "changes").glob("*.json"))],
                    hash={name: sha((HERE / name).read_bytes()) for name in ("reader.py", "audit.py")},
                    versions={arm: version(snapshots / arm) for arm in arms}, seed=20261224,
                    limits=dict(max_seconds_per_process=60, calls=0, usd=0), model=None, effort=None,
                    mode="isolated programmatic acceptance; no model")
    output.mkdir()
    save(output / "inputs.json", manifest)
    rng = random.Random(manifest["seed"])
    records = []
    for case in manifest["changes"]:
        for arm in rng.sample(arms, len(arms)):
            with tempfile.TemporaryDirectory(prefix="cnH-") as directory:
                start = time.perf_counter()
                cwd = Path(directory)
                stage(snapshots / arm, cwd)
                shutil.copytree(series / "base", cwd, dirs_exist_ok=True)
                targets = json.loads((cwd / "targets.json").read_bytes())
                writer = run(cwd, ["reader.py"])
                shutil.copyfile(series / "changes" / case, cwd / "openapi.json")
                raw = dict(writer=writer, readers={})
                for row in targets:
                    reader = run(cwd, ["reader.py", row["module"]])
                    raw["readers"][row["id"]] = reader
                    try:
                        summary = summarize(writer, reader, row)
                    except (KeyError, StopIteration, TypeError) as e:
                        summary = dict(client=row["id"], error=repr(e))
                    records.append(dict(case=Path(case).stem, arm=arm, **summary))
                raw["ms"] = round((time.perf_counter()-start)*1000, 3)
                raw["storage_bytes"] = sum(f.stat().st_size for f in cwd.glob("state.sqlite3*"))
                name = arm + "-" + Path(case).stem + ".json.gz"
                with gzip.open(output / name, "xb") as out:
                    out.write(packed(raw) + b"\n")
                print(name, [(r.get("action"), r.get("recorded"), str(r.get("error", ""))[-200:])
                             for r in records[-len(targets):]], flush=True)
    save(output / "observations.json", dict(utc=utc(), seconds=round(time.perf_counter()-started, 3),
                                            model_calls=0, usd=0, rows=records))
    print("observations SHA-256:", sha((output / "observations.json").read_bytes()))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4])
