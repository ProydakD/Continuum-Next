"""Проверка локальных веток next100 и накопительного журнала. Git, Python 3.11+."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[3]
SERIES = ROOT / "docs" / "next-100"
BASE = "365d2af59e15aec4da83a89fc8bb033c8ad70968"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8").strip()


def branches():
    output = git("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/next100")
    return dict(line.split() for line in output.splitlines())


def commits(refs, count):
    names = [f"next100/{n:03}" for n in range(1, count + 1)]
    for name in names:
        require(name in refs, f"missing branch: {name}")
    history = git("log", "--reverse", "--format=@@%H %P", "--name-status", "--no-renames",
                  BASE + ".." + refs[names[-1]])
    blocks = history.split("@@")[1:]
    require(len(blocks) == count, "unexpected commit count")
    parents = []
    previous = BASE
    for name, block in zip(names, blocks, strict=True):
        header, *files = block.splitlines()
        require(header.split() == [refs[name], previous], f"unexpected parent or tip: {name}")
        num = name[-3:]
        require(f"A\tdocs/next-100/{num}/README.md" in files, f"missing initial note: {num}")
        action = "A" if num == "001" else "M"
        require(f"{action}\tdocs/next-100/README.md" in files, f"missing cumulative change: {num}")
        parents.append(previous)
        previous = refs[name]
    return parents, previous


def document(path):
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    require(not text.startswith("\ufeff") and "\r" not in text and text.endswith("\n"), f"format: {path}")
    require(not re.search(r"[a-z]:[/\\]users[/\\]", text, re.I), f"local profile: {path}")
    for link in re.findall(r"\]\(([^ )]+)\)", text):
        target = link.split("#", 1)[0]
        if target and "://" not in target:
            dest = (path.parent / target).resolve()
            require(dest.is_relative_to(ROOT) and dest.is_file(), f"broken link: {path} -> {link}")
    return text


def validate(parents, folder=SERIES):
    numbers = [f"{n:03}" for n in range(1, len(parents) + 1)]
    rows = [s for s in document(folder / "README.md").splitlines() if s.startswith("| [")]
    if len(numbers) < 100:
        rows = rows[:len(numbers)]
    require(len(rows) == len(numbers), "number of index entries")
    if len(numbers) == 100:
        actual = sorted(p.name for p in folder.iterdir() if p.is_dir() and p.name.isdigit())
        require(actual == numbers, "unexpected cycle directories")
    kinds = Counter()
    for num, parent, row in zip(numbers, parents, rows, strict=True):
        parts = row.strip("|").split(" | ")
        require(len(parts) == 4, f"index columns: {num}")
        link, title, outcome, result = [s.strip() for s in parts]
        require(link == f"[{num}]({num}/README.md)", f"index order: {num}")
        text = document(folder / num / "README.md")
        require(text.startswith(f"# {num} · {title}\n"), f"title: {num}")
        require(f"Ветка `next100/{num}` · начало `{parent[:12]}`." in text, f"base: {num}")
        headings = ["## Что есть перед опытом", "## Выбор", "**Проверяю:**", "Другие варианты:",
                    "## Ход работы", "## Проверка", f"**{outcome}:** {result}"]
        remainder = text
        for heading in headings:
            section, marker, remainder = remainder.partition(heading)
            require(marker and (section.strip() or heading == "**Проверяю:**"), f"section {heading}: {num}")
            if heading == "## Ход работы":
                require(section.count("\n- ") >= 2, f"alternatives: {num}")
        require("→ код " in section and remainder.strip(), f"verification or limitations: {num}")
        kinds[outcome] += 1
    return dict(kinds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=int, default=100, metavar="1..100")
    parser.add_argument("--merged", action="store_true", help="проверить достижимость последнего шага из main")
    args = parser.parse_args()
    require(1 <= args.through <= 100, "through must be 1..100")
    parents, tip = commits(branches(), args.through)
    counts = validate(parents)
    if args.merged:
        git("merge-base", "--is-ancestor", tip, "refs/heads/main")
    print(json.dumps(dict(cycles=len(parents), base=BASE, tip=tip, checked_main=args.merged, outcomes=counts),
                     ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None
