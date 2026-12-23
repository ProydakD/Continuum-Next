"""Проверить локальные ветки lab100, их родителей и накопительные отчёты."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BASE = "f1850a7b6f89eb8c21f8a6df639e2b5f94620585"
TRACKS = ("search", "storage", "planning", "signals", "review", "archive", "report")
JOURNAL = "docs/lab-100"
OUTCOMES = {"Измерено", "Опровергнуто", "Подтверждено", "Принято", "Ограничение", "Исправлено", "Отклонено"}


def git(*args, stdin=None):
    return subprocess.check_output(["git", *args], cwd=ROOT, input=stdin)


def require(condition, error):
    if not condition:
        raise ValueError(error)


def blobs(paths):
    # Один процесс на все отчёты и промежуточные версии журналов.
    request = "".join(path + "\n" for path in paths)
    raw = git("cat-file", "--batch", stdin=request.encode())
    offset = 0
    for path in paths:
        end = raw.index(b"\n", offset)
        header = raw[offset:end].split()
        require(len(header) == 3 and header[1] == b"blob", "не найден " + path)
        offset = end + 1
        size = int(header[2])
        yield raw[offset:offset + size].decode("utf-8")
        offset += size + 1


def rows(content):
    result = {}
    for line in content.splitlines():
        if line.startswith("| ["):
            cells = [part.strip() for part in line.split("|")]
            require(len(cells) == 6 and all(cells[1:5]) and cells[3] in OUTCOMES, line)
            match = re.fullmatch(r"\[(\d{3})\]\(\1/README.md\)", cells[1])
            require(match is not None, line)
            key = int(match[1])
            require(key not in result, "повтор строки " + cells[1])
            result[key] = cells[2:5]
    return result


def parents(i):
    if i == 91:
        return [90, 13, 25, 37, 49, 61, 73, 85]
    if i == 86 or 2 <= i <= 85 and (i - 2) % 12 == 0:
        return [1]
    return [i - 1]


def verify(through, merged):
    refs = git("for-each-ref", "--format=%(refname:short) %(objectname) %(parent)", "refs/heads/lab100")
    branches = {}
    for line in refs.decode().splitlines():
        name, *commits = line.split()
        branches[name] = commits
    ids = list(range(1, through + 1))
    heads = {0: BASE}
    requests = []
    for i in ids:
        name = f"lab100/{i:03}"
        require(name in branches, "нет ветки " + name)
        tip, *actual = branches[name]
        require(actual == [heads[p] for p in parents(i)], "родители " + name)
        require(tip not in heads.values(), "общая вершина " + name)
        heads[i] = tip
        book = f"tracks/{TRACKS[(i - 2) // 12]}.md" if 2 <= i <= 85 else "README.md"
        requests.extend([f"{tip}:{JOURNAL}/{i:03}/README.md", f"{tip}:{JOURNAL}/{book}"])
    index = rows((ROOT / JOURNAL / "README.md").read_text(encoding="utf-8"))
    require(list(index)[:through] == ids, "пропуск или перестановка в сводке")
    if through == 100:
        folders = {f.name for f in (ROOT / JOURNAL).iterdir() if f.is_dir() and f.name.isdigit()}
        require(folders == {f"{i:03}" for i in ids}, "номера каталогов не совпадают")
        require(len(index) == len(branches) == 100, "лишняя запись или ветка")
    content = blobs(requests)
    for i in ids:
        report = next(content)
        log = next(content).replace("](../", "](")
        require(report.startswith(f"# {i:03} · ") and report.endswith("\n"), f"формат {i}")
        require(report.encode() == (ROOT / JOURNAL / f"{i:03}/README.md").read_bytes(), f"отчёт изменился: {i}")
        expected = list(range(1, i + 1))
        if 2 <= i <= 85:
            expected = list(range(2 + (i - 2) // 12 * 12, i + 1))
        elif 86 <= i <= 90:
            expected = [1, *range(86, i + 1)]
        saved = rows(log)
        require(list(saved) == expected and all(saved[n] == index[n] for n in expected),
                f"расхождение журнала {i}")
    if merged:
        require(through == 100, "проверка main только после 100")
        git("merge-base", "--is-ancestor", heads[100], "refs/heads/main")
    return {"branches": through, "reports": through, "head": heads[through], "merged": merged,
            "outcomes": dict(Counter(index[i][1] for i in ids))}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--through", type=int, default=100, help="последний завершённый номер (91–100)")
    cli.add_argument("--merged", action="store_true", help="потребовать вхождение серии в main")
    options = cli.parse_args()
    if not 91 <= options.through <= 100:
        cli.error("--through должен быть в диапазоне 91–100")
    print(json.dumps(verify(options.through, options.merged), ensure_ascii=False))
