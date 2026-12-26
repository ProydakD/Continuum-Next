"""Не редактор реальных записей: выпускаем новые пакеты из лабораторных событий."""
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
from test_273_pairs import ask, current, link, packet
from test_273_history import plan, reading

now = current()
base = [link("now", "scan.b", "main"), link("past", "first", "main")]


def color(words):
    palette = {}
    return [str(palette.setdefault(word, len(palette))) for word in words]


def measure(words, method, withdrawal):
    plans = [plan("first", words[0]), plan("alias", words[1])]
    items = reading("first", "b", "yes") + reading("alias", "a", "no")
    if withdrawal:
        items.append(dict(kind="withdraw", target=withdrawal, reason="retire"))
    links = base + ([link("past", "alias", method)] if method else [])
    result = ask(now, packet("past", plans, items), links)
    return dict(choice=result["recommended"], status=result["reason"],
                votes=[(row["used"], row["reason"]) for row in result["observations"]])


def main():
    stats = {arm: dict(changed=0, changed_choice=0) for arm in ("gray", "color", "independent")}
    n = 0
    for first, alias, method, drop in product(
            ["Check latency", "Reset clock", "reset clock"], ["Check latency", "Reset clock", "reset clock"],
            [None, "main", "other"], [None, "try.alias", "proof.alias", "alias", "proof.first"]):
        words = [first, alias]
        truth = measure(words, method, drop)
        variants = dict(gray=["x", "x"], color=color(words),
                        independent=["left:" + color([first])[0], "right:" + color([alias])[0]])
        for arm, labels in variants.items():
            assert not set(labels) & set(words)
            answer = measure(labels, method, drop)
            stats[arm]["changed"] += answer != truth
            stats[arm]["changed_choice"] += answer["choice"] != truth["choice"]
        n += 1
    print(json.dumps(dict(cases=n, changes=stats)))


main()
