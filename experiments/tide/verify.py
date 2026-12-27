"""Повтор проверенных локальных опытов. Запускать только в доверенной копии Git."""
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess as sp
import sys

LAB = Path(__file__).resolve().parent
ROOT = LAB.parents[1]
BASE = "30130542195075236973af375968b5cc1ff6d5e9"
TOTAL = 200
VERDICTS = {"signal": "сигнал", "mixed": "смешанный", "rejected": "отклонён"}


def git(*args):
    return sp.check_output(["git", *args], cwd=ROOT, encoding="utf-8").strip()


def require(value, message):
    if not value:
        raise ValueError(message)


def repeat(key):
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUTF8="1", PYTHONHASHSEED="47",
               PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = sp.run([sys.executable, "-B", LAB / key / "run.py"], env=env, cwd=ROOT,
                      capture_output=True, timeout=180, encoding="utf-8")
        if proc.returncode:
            return f"{key}: exit {proc.returncode}: {proc.stderr[-900:]}"
        expected = json.loads((LAB / key / "result.json").read_text("utf-8"))
        actual = json.loads(proc.stdout)
        options = dict(sort_keys=True, allow_nan=False)
        if json.dumps(expected, **options) != json.dumps(actual, **options):
            return f"{key}: разница с result.json"
    except (ValueError, OSError, sp.TimeoutExpired) as exc:
        return f"{key}: {exc}"
    return None


def replay(keys, jobs):
    errors = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for i, error in enumerate(pool.map(repeat, keys), 1):
            if error:
                errors.append(error)
                print(error, flush=True)
            if i % 25 == 0:
                print(f"processed {i}/{len(keys)}", flush=True)
    print(f"replay {len(keys)-len(errors)}/{len(keys)}")
    return int(bool(errors))

def history():
    # Связь фиксируем через граф Git, а не через часы коммитов и наличие веток в клоне.
    log = git("log", "--no-merges", "--format=@@%H %P", "--name-status", "--no-renames",
              f"{BASE}..HEAD", "--", "experiments/tide")
    parents, paths, additions = {}, {}, {}
    for line in log.splitlines():
        if line.startswith("@@"):
            sha, parents_of_commit = line[2:].split()
            paths[sha] = set()
            parents[sha] = parents_of_commit
        elif line:
            change, name = line.split("\t")
            path = name.removeprefix("experiments/tide/")
            paths[sha].add(path)
            if path[:3].isdigit() and change == "A":
                require(path not in additions, f"{path} created twice")
                additions[path] = sha
    return parents, paths, additions


def audit(branches):
    parents, paths, additions = history()
    counts = Counter()
    refs = dict(line.split() for line in git(
        "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/tide/").splitlines())
    keys = [f"{i:03}" for i in range(1, TOTAL + 1)]
    require({p.name for p in LAB.iterdir() if p.is_dir() and p.name.isdigit()} == set(keys),
            "unexpected set of cycle directories")
    previous = BASE
    for i, key in enumerate(keys):
        folder = LAB / key
        meta = json.loads((folder / "meta.json").read_text("utf-8"))
        status = meta["verdict"]
        require(status in VERDICTS, key)
        counts[status] += 1
        plan, result = additions[key + "/PLAN.md"], additions[key + "/result.json"]
        if i % 10 == 0:
            previous = BASE
        journal = f"journal-{i // 10 + 1:02}.md"
        require(parents[plan] == previous and paths[plan] == {key + "/PLAN.md"}, key + " plan")
        require(parents[result] == plan == meta["plan"], key + " ancestry")
        require(all(additions[key + "/" + name] == result
                    for name in ["meta.json", "run.py", "REPORT.md"]), key + " evidence")
        require(journal in paths[result], key + " journal update")
        require(f"({key}/REPORT.md)" in (LAB / journal).read_text("utf-8"), key + " journal link")
        require(meta["summary"] in (folder / "REPORT.md").read_text("utf-8"), key + " summary")
        if branches:
            require(refs.get("tide/" + key) == result, key + " branch")
        previous = result
    print(f"history {len(keys)}/{TOTAL}, branches={branches}, {dict(counts)}")
    return keys


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--branches", action="store_true", help="проверить локальные ветки tide/NNN")
    parser.add_argument("--replay", action="store_true", help="повторить все опыты")
    parser.add_argument("--cycle", type=int, choices=range(1, TOTAL + 1), metavar="N",
                        help="повторить один опыт")
    parser.add_argument("--jobs", type=int, default=3, choices=range(1, 9))
    args = parser.parse_args()
    keys = audit(args.branches)
    if args.cycle:
        return replay([f"{args.cycle:03}"], 1)
    if args.replay:
        return replay(keys, args.jobs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
