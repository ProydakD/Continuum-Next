"""P3/1: отдельный воспроизводимый адаптер 2.7.1, без подмены версии и эталона."""
import argparse
from collections import Counter
import gzip
import hashlib
from itertools import zip_longest
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_bytes((json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode())


def check(test, why):
    if not test:
        raise ValueError(why)


def replace(source, target, changes):
    text = source.read_text(encoding="utf-8")
    for old, new in changes:
        check(text.count(old) == 1, "unexpected reference adapter: " + old)
        text = text.replace(old, new)
    target.write_bytes(text.encode())


def adapt(repo, kit, work):
    work.mkdir(parents=True, exist_ok=False)
    code = work / "code"
    code.mkdir()
    with zipfile.ZipFile(repo / "artifacts/cn-261/continuum_next-2.6.1-py3-none-any.whl") as archive:
        archive.extractall(work / "fix261")
    for name in ("continuum_next", "experiments/cn_trials", "experiments/cn_experience"):
        shutil.copytree(repo / name, code / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(repo / "experiments/__init__.py", code / "experiments/__init__.py")
    name = "experiments/cn_trials/runner.py"
    source = kit / "reviews/270/price_sensitivity.py"
    replace(repo / name, code / name, [
        ('snap["candidate"] != "2.7.0"', 'snap["candidate"] != "2.7.1"'),
        ("freeze the 2.7.0 candidate", "freeze the 2.7.1 candidate")])
    replace(source, code / "sensitivity.py", [
        ('__version__ != "2.7.0"', '__version__ != "2.7.1"'),
        ("is for 2.7.0 only", "is for 2.7.1 only"), ("diagnostic-270-", "diagnostic-271-"),
        ('if (original["all"]["N1"], original["all"]["RESET"]) != (1843,1812):',
         'if original["all"]["solvable"] != 2160:'),
        ("Original P3 was not reproduced", "Unexpected denominator")])
    save(work / "adapter.json", dict(
        adapter="P3/1-271", driver=[sha(repo / name), sha(code / name)],
        sensitivity=[sha(source), sha(code / "sensitivity.py")],
        replay=sha(Path(__file__)), core={p.name:sha(p) for p in (code / "continuum_next").glob("*.py")}))


def rows(old, new, key):
    old_hash = hashlib.sha256()
    observed = hashlib.sha256()
    with gzip.open(old / (key + ".jsonl.gz"), "rb") as before, (new / (key + ".jsonl")).open("rb") as after:
        for a, b in zip(before, after, strict=True):
            old_hash.update(a)
            observed.update(b)
            left, right = json.loads(a), json.loads(b)
            check(left["id"] == right["id"], key + ": order changed")
            yield left, right
    which = "manifest.json" if key == "assignments" else "complete.json"
    for folder, digest in [(old, old_hash), (new, observed)]:
        check(digest.hexdigest() == read(folder / which)[key + "_hash"], key + ": digest mismatch")


def without_time(row):
    return {k:v for k,v in row.items() if not k.endswith("_ns")}


def compare(old, new):
    x, y = [read(path / "manifest.json") for path in (old, new)]
    check(all(x[k] == y[k] for k in ("inputs_hash", "specimens_hash")), "external worlds changed")
    left_plan, right_plan = [read(path / "plan.json") for path in (old, new)]
    check(right_plan["candidate"] == "2.7.1" and left_plan["candidate"] == "2.7.0", "version")
    diff = {k for k in set(left_plan) | set(right_plan) if left_plan.get(k) != right_plan.get(k)}
    check(diff <= {"snapshot_hash","files","candidate","python","sqlite","jobs"}, "different design")
    counts = Counter()
    groups = {}
    first = {}
    for pair, trial, verdict in zip(*(rows(old, new, k) for k in ("assignments", "trials", "judge")), strict=True):
        a,b = pair
        counts["assigned"] += 1
        check(a["id"] == trial[0]["id"] == verdict[0]["id"], "misaligned identity")
        check(a.pop("snapshot_hash") == left_plan["snapshot_hash"], "old snapshot")
        check(b.pop("snapshot_hash") == right_plan["snapshot_hash"] and a == b, "assignment drift")
        arm = a["history"] + ":" + a["strategy"]
        group = groups.setdefault(arm, Counter())
        group["assigned"] += 1
        one,two = trial
        calls = [[without_time(c) for c in r["calls"]] for r in trial]
        for field in ("plan_hash","snapshot_hash","projection_hash","history_hash","observations_hash",
                      "candidates_hash","action","proposal","reason","submitted","delivery"):
            if one[field] != two[field]:
                counts["changed_" + field] += 1
        if calls[0] != calls[1]:
            counts["changed_calls"] += 1
            group["changed_calls"] += 1
            for i,(l,r) in enumerate(zip_longest(*calls), 1):
                if l != r:
                    first.setdefault(arm,dict(id=a["id"], index=i, before=l, after=r,
                                              history=one["history_events"], same_input=one["history_events"]==two["history_events"]))
                    break
        if [c["actual"] for c in calls[0]] != [c["actual"] for c in calls[1]]:
            counts["changed_probe"] += 1
        for label,j in zip(("before","after"),verdict):
            group[label] += int(j["solved"])
        if verdict[0]["solved"] != verdict[1]["solved"]:
            counts["changed_solve"] += 1
        if any(one[f] != two[f] for f in ("action","proposal","submitted","delivery")):
            counts["changed_decision"] += 1
    check(counts["assigned"] == 72000, "incomplete P3")
    old_metrics, new_metrics = [read(path / "metrics.json") for path in (old,new)]
    check(new_metrics["audit"]["complete"], "incomplete audit")
    comparisons = []
    for history in right_plan["histories"]:
        for step in ("20","50","100"):
            for arm in right_plan["strategies"]:
                u,v = [m["histories"][history]["horizons"][step]["arms"][arm] for m in (old_metrics,new_metrics)]
                comparisons.append(dict(history=history,step=step,arm=arm,
                    changes={k:[u[k],v[k]] for k in u if k!="time" and u[k]!=v[k]}))
    return dict(design_diff=sorted(diff), external_worlds={k:x[k] for k in ("inputs_hash","specimens_hash")},
                same_assignments_except_snapshot=counts["assigned"], totals=counts, groups=groups,
                changed_probe=counts["changed_probe"], changed_decision=counts["changed_decision"],
                first_call_difference=first, comparisons=comparisons,
                equal_groups=sum(not row["changes"] for row in comparisons))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo","kit","work"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    repo,kit,work = [p.resolve() for p in (args.repo,args.kit,args.work)]
    if not args.resume:
        adapt(repo,kit,work)
    code = work / "code"
    reference = repo / "artifacts/cn-270/trials"
    run = work / "public"
    def execute(label, *cmd):
        args = [sys.executable,"-B","-X","utf8",*map(str,cmd)]
        output = subprocess.run(args,cwd=code,capture_output=True)
        for key,value in (("stdout",output.stdout),("stderr",output.stderr),("exit",str(output.returncode).encode())):
            (work / f"{label}.{key}").write_bytes(value)
        save(work / (label+".command.json"),args)
        if output.returncode:
            raise RuntimeError(label + ": " + output.stderr[-500:].decode(errors="replace"))
        print(label,"OK",flush=True)
    paths = ["--run",run,"--private",work/"private","--fix261",work/"fix261"]
    if not (run / "manifest.json").exists():
        execute("prepare","-m","experiments.cn_trials","prepare","--series","holdout","--seed",27061224,"--jobs",6,*paths)
    for k in ("inputs_hash","specimens_hash"):
        check(read(reference/"manifest.json")[k] == read(run/"manifest.json")[k], k)
    execute("run","-m","experiments.cn_trials","run",*paths)
    if not (run/"metrics.json").exists():
        execute("metrics","-m","experiments.cn_trials.metrics",run,"--out",run/"metrics.json")
    result = compare(reference,run)
    save(work / "comparison.json",result)
    print(result["totals"],result["equal_groups"],flush=True)
    execute("sensitivity","sensitivity.py","--repo",".","--jobs",6)
    sensitivity = read(work / "sensitivity.stdout")
    for arm in ("N1","RESET"):
        check(sensitivity["identity"]["all"][arm]==result["groups"]["own:"+arm]["after"], "identity != replay")
    print(sensitivity["identity"]["all"],sensitivity["all_six"]["all"])


if __name__ == "__main__":
    main()
