"""Сверка происхождения 100 опытов без запуска исследовательского кода."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import subprocess

LAB = Path(__file__).resolve().parent
ROOT = LAB.parents[1]
REL = LAB.relative_to(ROOT).as_posix()
BASE = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"
SAMPLE = "d81748d85beba5030dbe55e60c21ac26860eaca3"
TOPICS = [
    "Наследование поведения",
    "Археология Git",
    "Несбывшиеся истории",
    "Инициатива памяти",
    "Распределённые свидетели",
    "Наследование провала",
    "Перенос без общих имён",
    "Управляемое забывание",
    "Ожидаемые события",
    "Новые сессии агентов",
]
LABELS = {"signal": "сигнал", "mixed": "смешанный", "refuted": "отклонён"}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8").strip()


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def ancestry():
    git("merge-base", "--is-ancestor", SAMPLE, "HEAD")
    lines = git("log", "--no-merges", "--name-only", "--format=@%H %P",
                BASE + ".." + SAMPLE, "--", REL).splitlines()
    parents, paths, changes = {}, defaultdict(set), defaultdict(set)
    for line in lines:
        if line.startswith("@"):
            commit, parent = line[1:].split()
            parents[commit] = parent
        elif line:
            path = line.removeprefix(REL + "/")
            paths[commit].add(path)
            changes[path].add(commit)
    return parents, paths, changes


def check(branches):
    parents, paths, changes = ancestry()
    refs = dict(line.split() for line in git("for-each-ref", "--format=%(refname:short) %(objectname)",
                                             "refs/heads/wildwood").splitlines()) if branches else {}
    grouped = {f"{i:03d}" for i in range(1, 101)}
    require({p.name for p in LAB.iterdir() if p.is_dir() and p.name.isdigit()} == grouped,
            "ожидались папки 001–100")
    if branches:
        require({ref[9:] for ref in refs if re.fullmatch("wildwood/[0-9]{3}", ref)} == grouped,
                "список локальных веток отличается")
    git("diff", "--exit-code", "--quiet", SAMPLE, "--", f"{REL}/[0-9]*",
        f"{REL}/journal-*.md", f"{REL}/replay.py", f"{REL}/panel.py")
    output = ["# Журнал 100 опытов · Wildwood", "",
              "Слева — замысел до прогона, справа — итог и наблюдения. "
              "Короткие SHA соответствуют плану и вершине ветки. "
              "Нумерация не задаёт порядок между направлениями.", ""]
    counts, titles, tips = Counter(), set(), set()
    for i in range(1, 101):
        tag = f"{i:03}"
        branch = "wildwood/" + tag
        folder = LAB / tag
        track = (i - 1) // 10
        journal = f"journal-{track + 1:02}.md"
        if i % 10 == 1:
            output.extend([f"## {tag}–{i + 9:03} · [{TOPICS[track]}]({journal})", "",
                           "| Опыт | План → итог | Статус | Наблюдение |", "|---|---|---|---|"])
        record = json.loads((folder / "record.json").read_text(encoding="utf-8"))
        title, verdict = record["title"], record["verdict"]
        require(record["number"] == i and title not in titles, tag)
        titles.add(title)
        require((folder / "PLAN.md").read_text(encoding="utf-8").splitlines()[0] == "# " + title, tag)
        require((folder / "REPORT.md").stat().st_size > 0, tag)
        metrics = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        require(isinstance(metrics, dict) and metrics, tag)
        log = (LAB / journal).read_text(encoding="utf-8")
        require(log.count(f"]({tag}/PLAN.md)") == 1 and record["summary"] in log, journal)

        plan, = changes[tag + "/PLAN.md"]
        complete, = changes[tag + "/record.json"]
        require(paths[plan] == {tag + "/PLAN.md"}, "неизолированный план " + tag)
        require(complete in changes[journal] and complete in changes[tag + "/result.json"], tag)
        commits = set().union(*(s for k, s in changes.items() if k.startswith(tag + "/")))
        tip, = commits - {parents[c] for c in commits}
        chain = []
        cursor = tip
        while cursor in commits:
            chain.append(cursor)
            cursor = parents[cursor]
        require(set(chain) == commits and chain[-1] == plan and plan != complete, tag)
        require(i % 10 == 1 or cursor == previous, "разрыв цепочки " + tag)
        code, = changes[tag + "/run.py"]
        require(chain.index(complete) <= chain.index(code) < chain.index(plan), tag)
        if track == 9:
            require(code != complete and complete in changes[tag + "/responses.json"], tag)
            replies = json.loads((folder / "responses.json").read_text(encoding="utf-8"))
            require(set(replies) == set("abc" if i == 97 else "ab"), tag)
            for key, answer in replies.items():
                require(changes[f"{tag}/{key}.txt"] == {code} and answer.strip(), tag)
        if branches:
            require(refs.get(branch) == tip, branch)
        require(tip not in tips, tag)
        tips.add(tip)
        previous = tip
        counts[verdict] += 1
        note = record["summary"].replace("|", "&#124;")
        label = title.replace("|", "&#124;")
        output.append(f"| [{tag} · {label}]({tag}/PLAN.md) | `{plan[:9]}` → `{tip[:9]}` "
                      f"| [{LABELS[verdict]}]({tag}/REPORT.md) | {note} [JSON]({tag}/result.json) |")
        if i % 10 == 0:
            output.append("")
    return "\n".join(output), counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branches", action="store_true", help="проверить ещё и локальные имена веток")
    parser.add_argument("--create-index", action="store_true", help="только первоначальное создание INDEX.md")
    args = parser.parse_args()
    rendered, totals = check(args.branches)
    index = LAB / "INDEX.md"
    if args.create_index:
        with index.open("x", encoding="utf-8", newline="\n") as out:
            out.write(rendered)
    require(index.read_bytes() == rendered.encode("utf-8"), "индекс расходится с записями")
    print(json.dumps(dict(cycles=totals.total(), verdicts=totals, branches_checked=args.branches),
                     sort_keys=True))
