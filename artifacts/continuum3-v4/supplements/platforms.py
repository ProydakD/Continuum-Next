"""Сверка имён и статусов, без суммирования одних и тех же тестов."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT.parent / "cn-271" / "accepted"


def results(directory, name):
    text = (directory / (name + ".stderr")).read_text(encoding="utf-8")
    # Отладка asyncio иногда печатает длительность между "... " и вердиктом unittest.
    text = re.sub(r"Executing <Task [^\n]+ took \d+\.\d+ seconds\n", "", text)
    rows = re.findall(r"^test\S+ \(([^)]+)\) \.\.\. (ok|skipped .+)$", text, flags=re.MULTILINE)
    status = int((directory / (name + ".exit")).read_text(encoding="ascii"))
    if status or len(rows) != len(dict(rows)) or len(rows) != 740:
        raise ValueError(f"{name}: {len(rows)} test entries, exit {status}")
    return dict(rows)


def main():
    win = results(CANDIDATE / "logs", "final-full")
    first = results(ROOT / "logs", "ubuntu-full-source")
    linux = results(ROOT / "logs", "ubuntu-full-optional")
    if win.keys() != linux.keys() or win.keys() != first.keys():
        raise ValueError("unmatched test names")
    print(json.dumps({
        "distinct_tests": len(win),
        "passed_win": sum(s == "ok" for s in win.values()),
        "passed_linux": sum(s == "ok" for s in linux.values()),
        "passed_on_either": sum("ok" in (win[k], linux[k]) for k in win),
        "passed_on_both": sum(win[k] == linux[k] == "ok" for k in win),
        "exceptions": {k: {"windows": win[k], "linux": linux[k], "linux_before_extras": first[k]}
                       for k in win if {win[k], linux[k], first[k]} != {"ok"}},
    }, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
