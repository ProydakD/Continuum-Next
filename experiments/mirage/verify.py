"""История и локальный повтор Mirage. Запускать только на доверенной копии."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

LAB = Path(__file__).resolve().parent
ROOT = LAB.parents[1]
BASE = "3a726c1107ccefb5f77bc25144be0190aad89c13"
RECORDED = "ed531b68dd7a41efdb6b7816870b94edd3e71769"
STATUS = {"signal": "сигнал", "mixed": "смешанный", "refuted": "отклонён"}
TRACKS = (
    "Внимание и прерывания", "Разные языки и опыт", "Координация авторов",
    "Как понимать поправки", "Хранение и чтение", "Право на забвение",
    "Геометрия проекта", "Память в языке Python", "Работа в паузах",
    "Как рождать новые вопросы", "Память вне окна поиска",
    "Принципы из других областей", "Первые ответы независимых сессий",
)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8").strip()


def require(condition, label):
    if not condition:
        raise ValueError(label)


def history():
    commits = {}
    owners = {}
    # Не привязываемся к наличию локальных имён веток в другом клоне.
    lines = git("log", "--no-merges", "--format=@@%H %P", "--name-status",
                "--no-renames", f"{BASE}..{RECORDED}", "--", "experiments/mirage")
    for line in lines.splitlines():
        if line.startswith("@@"):
            sha, parent = line[2:].split()
            paths = set()
            commits[sha] = parent, paths
        elif line:
            change, path = line.split("\t")
            path = path.removeprefix("experiments/mirage/")
            paths.add(path)
            if path[:3].isdigit() and change == "A":
                require(path not in owners, f"duplicate addition: {path}")
                owners[path] = sha
    return commits, owners


def audit(branches):
    git("merge-base", "--is-ancestor", RECORDED, "HEAD")
    git("diff", "--exit-code", "--name-only", RECORDED, "--",
        "experiments/mirage/[0-9]*", "experiments/mirage/journal-*.md",
        "continuum_next", "tests/test_270_planning.py", "examples/search-cases.json",
        "examples/search-transfer.json")
    commits, owners = history()
    refs = dict(line.split() for line in git(
        "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/mirage/"
    ).splitlines())
    index = ["# Mirage · 100 исследовательских циклов", "",
             "Номер — ссылка на постановку. Статус ведёт к разбору. Внутри серии каждый опыт "
             "начинается на результате предыдущего. Между сериями ветки независимы.", ""]
    counts = Counter()
    require({p.name for p in LAB.iterdir() if p.is_dir() and p.name.isdigit()}
            == {f"{i:03}" for i in range(1, 101)}, "expected 100 folders")
    for track, title in enumerate(TRACKS, 1):
        previous = BASE
        journal = f"journal-{track:02}.md"
        notes = (LAB / journal).read_text(encoding="utf-8")
        index.extend([f"## [{track:02} · {title}]({journal})", "",
                      "| Цикл | План → итог | Статус | Наблюдение |", "|---|---|---|---|"])
        for i in range(8 * track - 7, min(8 * track, 100) + 1):
            n = f"{i:03}"
            folder = LAB / n
            record = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            plan, end = record["plan"], owners[n + "/meta.json"]
            require(commits[plan] == (previous, {n + "/PLAN.md"}), f"{n}: plan ancestry")
            require(plan == owners[n + "/PLAN.md"], f"{n}: plan identity")
            parent, files = commits[end]
            separate = i >= 97
            if separate:
                prep, cards = commits[parent]
                require(prep == plan and n + "/run.py" in cards and
                        any(p.endswith(".txt") for p in cards) and
                        all(p.startswith(n + "/") for p in cards), f"{n}: stimuli")
                require(owners[n + "/responses.json"] == end, f"{n}: responses")
            else:
                require(parent == plan, f"{n}: result ancestry")
            require(owners[n + "/run.py"] == (parent if separate else end), f"{n}: sensor")
            require(journal in files and all(p.startswith(n + "/") or p == journal for p in files)
                    and owners[n + "/REPORT.md"] == owners[n + "/result.json"] == end,
                    f"{n}: result files")
            if branches:
                require(refs.get(f"mirage/{n}") == end, f"{n}: branch")
            previous = end
            status, summary = record["status"], record["summary"]
            heading = (folder / "PLAN.md").read_text(encoding="utf-8").splitlines()[0]
            require(heading == "# " + record["title"] and summary in notes and
                    f"mirage/{n}" in notes, f"{n}: journal")
            counts[status] += 1
            index.append(f"| [{n} · {record['title']}]({n}/PLAN.md) | "
                         f"`{plan[:10]}` → `{end[:10]}` | "
                         f"[{STATUS[status]}]({n}/REPORT.md) | {summary} "
                         f"[JSON]({n}/result.json) |")
        index.append("")
    return "\n".join(index), counts


def replay(number):
    folder = LAB / f"{number:03}"
    command = [sys.executable, "-B", "-X", "utf8", folder / "run.py"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=360,
                            env=dict(os.environ, PYTHONHASHSEED="73", PYTHONUTF8="1"))
    if result.returncode or result.stderr:
        raise RuntimeError(f"{number:03}: exit={result.returncode} stderr={result.stderr!r}")
    expected = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    actual = json.loads(result.stdout)
    require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
            f"{number:03}: measurement changed")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branches", action="store_true", help="сверить локальные имена")
    parser.add_argument("--index", action="store_true", help="собрать INDEX.md из журналов и Git")
    parser.add_argument("--replay", nargs="*", type=int, help="повторить все либо указанные номера")
    args = parser.parse_args()
    index, counts = audit(args.branches)
    target = LAB / "INDEX.md"
    if args.index:
        target.write_text(index, encoding="utf-8", newline="\n")
    else:
        require(index == target.read_text(encoding="utf-8"), "INDEX.md differs from records")
    print("history:", dict(sorted(counts.items())), "local branches:", args.branches, flush=True)
    if args.replay is not None:
        numbers = args.replay or list(range(1, 101))
        require(all(1 <= i <= 100 for i in numbers), "cycle number outside 001..100")
        with ThreadPoolExecutor(max_workers=3) as pool:
            checked = list(pool.map(replay, numbers))
        print("matched:", len(checked), " ".join(f"{n:03}" for n in checked))


if __name__ == "__main__":
    main()
