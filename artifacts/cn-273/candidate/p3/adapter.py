"""Открытая P3/1: независимый повтор из wheel, без правок в зафиксированных испытаниях."""
import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


def require(result, reason):
    if not result:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_bytes())


def save(path, doc):
    path.write_bytes((json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def records(folder, name, packed):
    manifest = read(folder / ("manifest.json" if name == "assignments" else "complete.json"))
    path = folder / (name + (".jsonl.gz" if packed else ".jsonl"))
    seen = sha256()
    with (gzip.open if packed else open)(path, "rb") as stream:
        for line in stream:
            seen.update(line)
            yield json.loads(line)
    require(manifest[name + "_hash"] == seen.hexdigest(), name + " digest")


def clean(record):
    if isinstance(record, list):
        return [clean(item) for item in record]
    if not isinstance(record, dict):
        return record
    return {k: clean(v) for k, v in record.items() if not k.endswith(("_ns", "_hash"))}


def compare(old, new):
    plans = [read(folder / "plan.json") for folder in (old, new)]
    require(plans[0]["candidate"] == "2.7.1", "reference")
    changed = sorted(k for k in plans[0].keys() | plans[1].keys() if plans[0].get(k) != plans[1].get(k))
    require(set(changed) <= {"snapshot_hash", "files", "candidate", "python", "sqlite"}, "plan")
    counts = Counter(dict(decisions=0, probes=0, calls=0, verdicts=0, other=0))
    hashes = Counter()
    first = {}
    groups = {}
    streams = [records(folder, kind, packed) for kind in ("assignments", "trials", "judge")
               for folder, packed in ((old, True), (new, False))]
    ids = set()
    for a, b, x, y, j, k in zip(*streams, strict=True):
        key = a["id"]
        require(key not in ids and all(rec["id"] == key for rec in (b, x, y, j, k)), "duplicate or order")
        ids.add(key)
        for row, plan in zip((a, b), plans):
            require(row.pop("snapshot_hash") == plan["snapshot_hash"], "snapshot")
        require(a == b, "assignment drift")
        for u, v in ((x, y), (j, k)):
            for field in u.keys() | v.keys():
                if field.endswith("_hash") and u.get(field) != v.get(field):
                    hashes[field] += 1
        left, right = clean(x), clean(y)
        decisions = ("action", "proposal", "submitted", "delivery", "reason")
        lcall, rcall = left.pop("calls"), right.pop("calls")
        flags = {"probes": [c["actual"] for c in lcall] != [c["actual"] for c in rcall],
                 "calls": lcall != rcall, "verdicts": clean(j) != clean(k),
                 "decisions": any(left[n] != right[n] for n in decisions),
                 "other": any(left.get(n) != right.get(n) for n in left.keys() | right.keys() if n not in decisions)}
        counts.update(flags)
        for field, differs in flags.items():
            if differs:
                first.setdefault(field, key)
        group = groups.setdefault(a["history"] + ":" + a["strategy"], Counter())
        group.update(dict(assigned=1, old_solved=j["solved"], new_solved=k["solved"]))
    require(len(ids) == 72000, "incomplete panel")
    before, after = [read(p / "metrics.json") for p in (old, new)]
    require(after["audit"]["complete"], "audit")
    comparisons = {}
    for h in plans[0]["histories"]:
        for arm in plans[0]["strategies"]:
            for horizon in ("20", "50", "100"):
                u, v = (m["histories"][h]["horizons"][horizon]["arms"][arm] for m in (before, after))
                comparisons[f"{h}:{arm}:{horizon}"] = {f: [u[f], v[f]] for f in u if f != "time" and u[f] != v[f]}
    return dict(assigned=len(ids), plan_changes=changed, changed=counts, changed_hashes=hashes,
                first_difference=first, groups=groups, comparisons=comparisons,
                equal_groups=sum(not row for row in comparisons.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "wheel", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--version", choices=("2.7.1", "2.7.2", "2.7.3"), required=True)
    opts = parser.parse_args()
    root, wheel, work = (p.resolve() for p in (opts.repo, opts.wheel, opts.out))
    ref = root / "artifacts/cn-271/accepted/p3"
    code, run, fix = work / "code", work / "public", work / "fix261"
    identity = dict(wheel=digest(wheel), version=opts.version, driver=digest(Path(__file__)),
                    old_runner=digest(ref / "runner.py"))
    if opts.version == "2.7.1":
        require(identity["wheel"] == "b02116bd003b87ae827ecd5eef245e7fdbc6b0057bd49fd7328a9d66416aa136", "271")
    if not work.exists():
        code.mkdir(parents=True)
        for pkg in ("cn_experience", "cn_trials"):
            loc = Path("experiments") / pkg
            shutil.copytree(root / loc, code / loc, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(root / "experiments/__init__.py", code / "experiments/__init__.py")
        with zipfile.ZipFile(wheel) as z:
            z.extractall(code)
        with zipfile.ZipFile(root / "artifacts/cn-261/continuum_next-2.6.1-py3-none-any.whl") as z:
            z.extractall(fix)
        # Отдельный драйвер требует конкретную версию, не меняет исторический файл и не отключает проверку.
        guard = (ref / "runner.py").read_bytes()
        require(guard.count(b"2.7.1") == 2, "wrong historical guard")
        (code / "experiments/cn_trials/runner.py").write_bytes(guard.replace(b"2.7.1", opts.version.encode()))
        save(work / "identity.json", identity)
    require(read(work / "identity.json") == identity, "resume requires same inputs")

    def execute(label, *args):
        process = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", *map(str, args)],
                                 cwd=code, capture_output=True)
        (work / (label + ".stdout")).write_bytes(process.stdout)
        (work / (label + ".stderr")).write_bytes(process.stderr)
        save(work / (label + ".exit"), process.returncode)
        process.check_returncode()
        print(label, "ok", flush=True)

    paths = ["--run", run, "--private", work / "private", "--fix261", fix]
    if not (run / "manifest.json").exists():
        execute("prepare", "experiments.cn_trials", "prepare", "--series", "holdout",
                "--seed", 27061224, "--jobs", 6, *paths)
    for field in ("inputs_hash", "specimens_hash"):
        require(read(ref / "manifest.json")[field] == read(run / "manifest.json")[field], field)
    plan = read(run / "plan.json")
    require(plan["candidate"] == opts.version, "unexpected version")
    if not (run / "complete.json").exists():
        execute("run", "experiments.cn_trials", "run", *paths)
    if not (run / "metrics.json").exists():
        execute("metrics", "experiments.cn_trials.metrics", run, "--out", run / "metrics.json")
    result = compare(ref, run)
    save(work / "comparison.json", result)
    print(result["assigned"], result["changed"], result["changed_hashes"], result["equal_groups"])
    require(not result["first_difference"] and result["equal_groups"] == 90, "review differences")


if __name__ == "__main__":
    main()
