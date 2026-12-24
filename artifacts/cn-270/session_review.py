"""Повтор судьи на копиях закрытых результатов P5. Не вызывает читателей и не открывает пользовательские БД.
python -I -B -X utf8 session_review.py PATH_TO_SEALED_OPERATOR_ROOT
"""
from hashlib import sha256
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "sessions"


def read(path):
    return json.loads(path.read_bytes())


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def schedule(plan):
    rng = random.Random(plan["seed"])
    jobs = iter(plan["assignments"])
    for step in range(1, 7):
        probes = {"p" + str(name): n + 1 for n, name in enumerate(rng.sample(range(100, 1000), 3))}
        for arm in rng.sample(("none", "B2", "S0", "N1"), 4):
            job = next(jobs)
            assert job["strategy"] == arm and job["step"] == step
            assert job["id"] == rng.randbytes(10).hex()
            assert all(probes[m] == cost for m, cost in job["candidates"].items())
    assert next(jobs, None) is None


def audit(source, work):
    plan = read(PUBLIC / "plan.json")
    schedule(plan)
    assert plan == read(source / "public/plan.json")
    assert digest(plan) == read(source / "vault/anchor.json") == read(PUBLIC / "manifest.json")["plan_sha"]
    source_files = read(ROOT / "candidate270.snapshot.json")["files"]
    engine = source / "engine"
    files = {f.relative_to(engine).as_posix(): sha256(f.read_bytes()).hexdigest()
             for f in engine.rglob("*.py")}
    assert digest(files) == plan["tools"]["engine_sha"]
    assert files == {k: v for k, v in source_files.items() if k.endswith(".py") and k.startswith(
        ("continuum_next/", "experiments/cn_sessions/", "experiments/cn_experience/"))} | {
        "experiments/__init__.py": sha256(b"").hexdigest()}
    shutil.copytree(engine, work / "engine")
    (work / "public").mkdir()
    shutil.copyfile(PUBLIC / "plan.json", work / "public/plan.json")
    private = source / "vault"
    old_trials = {t["id"]: t for t in map(json.loads, (PUBLIC / "trials.jsonl").read_bytes().splitlines())}
    old_judges = {v["id"]: v for v in map(json.loads, (PUBLIC / "judgments.jsonl").read_bytes().splitlines())}
    dbs, profiles, readers = set(), set(), set()
    commands = delivered = correct = 0
    for job in plan["assignments"]:
        tag = job["id"]
        folder = source / "readers" / tag
        assert list(folder.iterdir()) == [folder / "run.py"]
        assert digest((folder / "run.py").read_text(encoding="utf-8")) == plan["reader_launcher_sha"]
        base, home = private / tag, work / "vault" / tag
        for path, group in [(base / "ledger.db", dbs), (base / "profile", profiles), (folder, readers)]:
            stat = path.stat()
            assert stat.st_ino and not path.is_symlink()
            group.add((stat.st_dev, stat.st_ino))
        frozen = read(base / "verdict.json")
        assert frozen == {"trial": old_trials[tag], "judgment": old_judges[tag]}
        shutil.copytree(base, home, ignore=shutil.ignore_patterns("verdict.json"))
        subprocess.run([sys.executable, "-I", "-B", "-X", "utf8",
                        work / "engine/experiments/cn_sessions/judge.py", home], check=True,
                       cwd=home / "profile", timeout=30, capture_output=True)
        repeated = read(home / "verdict.json")
        for record in (frozen, repeated):
            v, t = record["judgment"], record["trial"]
            assert v.pop("trial_sha") == digest(t)
            for name in ("judged", "elapsed_seconds", "judge_seconds", "operator_seconds"):
                t.pop(name)
        assert repeated == frozen
        commands += len(repeated["trial"]["events"])
        delivered += int(repeated["judgment"]["accepted"])
        correct += int(repeated["judgment"]["correct"])
    assert len(dbs) == len(profiles) == len(readers) == len(old_trials) == len(old_judges) == 24
    return dict(plan=digest(plan), engine=digest(files), launch_order_matches_seed=True,
                distinct_ledgers=len(dbs), distinct_profiles=len(profiles), distinct_reader_dirs=len(readers),
                matching_commands=commands, rejudged=len(old_judges), accepted=delivered,
                correct_actions=correct, new_reader_sessions=0, isolation="open")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    with tempfile.TemporaryDirectory(prefix="cn-rejudge-") as tmp:
        print(json.dumps(audit(Path(sys.argv[1]).resolve(), Path(tmp)), sort_keys=True, indent=2))
