"""2.7.2 → 2.7.3 → откат → 2.7.3 на новой распаковке git archive."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import zipfile

from run_record import run


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "out", "kit", "wheel"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--bash", default="bash")
    args = parser.parse_args()
    args.work = args.work.resolve()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    args.work.mkdir(parents=True)
    here = Path(__file__).resolve().parent
    patch = here / "source.patch"
    manifest = json.loads((here / "BASE.json").read_bytes())
    require(sha(patch) == manifest["candidate_patch"], "patch hash")
    tree = args.work / "copy"
    selected = "continuum_next/planning_history.py"
    with zipfile.ZipFile(args.archive) as source:
        original = {f.filename: hashlib.sha256(source.read(f)).hexdigest() for f in source.infolist()
                    if not f.is_dir()}
        source.extractall(tree)
    target = original | {k: v["new"] for k, v in manifest["files"].items()}
    require(all(original.get(k) == v["base"] for k, v in manifest["files"].items()), "base files")
    history = []
    statuses = []
    for label, state, rc in (("BASELINE", original, 1), ("MODIFIED", target, 0),
                             ("ROLLBACK", original, 1), ("REAPPLIED", target, 0)):
        if state is target:
            for check in (True, False):
                cmd = ["git", "-c", "core.autocrlf=false", "apply"] + (["--check"] if check else [])
                run(args.out / (label + ("-check" if check else "-apply")), [*cmd, patch], cwd=tree).check_returncode()
        if label == "ROLLBACK":
            independent = args.work / "planning_history.py"
            shutil.copyfile(tree / selected, independent)
            for name, path in (("file", independent.name), ("tree", tree.name)):
                run(args.out / f"rollback-{name}", [args.bash, (here / "ROLLBACK.sh").as_posix(), path],
                    cwd=args.work).check_returncode()
            require(sha(independent) == original[selected], "individual rollback")
        actual = {f.relative_to(tree).as_posix(): sha(f) for f in tree.rglob("*") if f.is_file()}
        require(actual == state, f"file drift: {label}: {list(set(actual.items()) ^ set(state.items()))[:3]}")
        result = run(args.out / label, [sys.executable, "-I", "-S", "-B", "-X", "utf8",
                    args.kit.resolve() / "tools/check_273.py", "--repo", tree, "--stage", "after"], cwd=args.work)
        statuses.append(result.returncode)
        data = json.loads(result.stdout)
        require(result.returncode == rc and data["failures"] == 24 * rc and data["checks"] == 216
                and data["choice_changes"] == 8 * rc and data["legacy_272"]["passed"] == 14, label)
        history.append(dict(state=label, files=len(actual), file_sha256=actual[selected],
                            stdout=hashlib.sha256(result.stdout).hexdigest(),
                            exit=result.returncode, failures=data["failures"], choices=data["choice_changes"]))
    require([h["stdout"] for h in history[:2]] == [h["stdout"] for h in history[2:]], "output not repeatable")
    run(args.out / "rebuild", [sys.executable, "-B", "-X", "utf8", "-m", "build", "--no-isolation",
        "--wheel", "--outdir", args.work / "rebuilt"], cwd=tree,
        env=dict(os.environ, SOURCE_DATE_EPOCH=str(manifest["source_date_epoch"]),
                 PYTHONDONTWRITEBYTECODE="1")).check_returncode()
    wheel = sha(args.work / "rebuilt" / args.wheel.name)
    require(sha(args.wheel) == wheel, "wheel differs")
    summary = dict(patch=sha(patch), history=history, statuses=statuses, rebuilt=wheel)
    (args.out / "verified.json").write_bytes((json.dumps(summary, indent=2) + "\n").encode())
    print(summary)


if __name__ == "__main__":
    main()
