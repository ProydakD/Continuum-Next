"""Проверки исполнимости корпуса. Не выводит значений, разметки или ключа."""
from __future__ import annotations

import argparse
from copy import deepcopy

from .provider import events, observe, reset
from .snapshots import SOURCES, digest, manifests, url


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validate(meta):
    family = meta["family"]
    rows = meta["events"]
    require(meta["url"] == url(family), "URL")
    require(meta["license"] == "MIT" and meta["license_file"] == SOURCES[family][1], "Лицензия")
    require(len(rows) == len({row["event"] for row in rows}) == 8, "Пропуск или дубль")
    require(sorted(r["event"] for r in rows) == [r["event"] for r in rows], "Порядок")
    files = meta["files"]
    require(set(files) == {row[key] for row in rows for key in ("old_sha", "new_sha")}, "Снимки")
    for sha, hashes in files.items():
        require(len(sha) == 40 and int(sha, 16) > 0, "SHA")
        require(set(hashes) == set(SOURCES[family][1:]), "Файлы")
        require(all(len(s) == 64 and int(s, 16) > 0 for s in hashes.values()), "SHA-256")
    transitions = set()
    for row in rows:
        require(set(row) == {"new_sha", "old_sha", "commit_date", "changed", "inputs",
                             "summary", "kind", "event", "target_index"}, "Лишние поля события")
        old, new = row["old_sha"], row["new_sha"]
        event = digest(f"{old}:{new}".encode())[:12]
        require(row["event"] == event, "Неверный ID")
        target = int(digest(f"cn3:c:20261227:{event}".encode())[:2], 16) % 8
        require(row["target_index"] == target, "Подмена цели C")
        require(len(row["inputs"]) == 4, "Размер входа")
        for probe in row["inputs"]:
            require(set(probe) == {"call", "args", "kwargs"}, "Лишние поля клиента")
            require(probe["args"] and isinstance(probe["args"], list) and probe["kwargs"] == {}, "Аргументы")
        paths = SOURCES[family][2:]
        changed = [p for p in paths if files[old][p] != files[new][p]]
        require(changed and sorted(changed) == sorted(row["changed"]), "Изменения кода")
        transitions.add(tuple(tuple(files[s][p] for p in paths) for s in (old, new)))
    require(len(transitions) == len(rows), "Копия перехода в коде")


def check(split):
    for meta in manifests(split):
        validate(meta)
        family = meta["family"]
        source = [r for r in events(split) if r["family"] == family]
        untouched = deepcopy(source)
        changed_primary = all_same = False
        for record in source:
            observations = []
            for side in ("before", "after"):
                output = observe(record, side)
                require(output == observe(record, side), "Нестабильный результат")
                require([i["slot"] for i in output["items"]] == [0, 1, 2, 3], "Порядок")
                values = [i["value"] for i in output["items"]]
                sub = dict(record, inputs=[record["inputs"][i] for i in (3, 0)])
                require(observe(sub, side) == {"items": [
                    {"slot": 0, "value": values[3]}, {"slot": 1, "value": values[0]},
                ]}, "Зависимость от соседних проб")
                observations.append(values)
            before, after = observations
            require(before[3] == after[3], "Контроль нестабилен")
            changed_primary |= before[0] != after[0]
            all_same |= before == after
        require(changed_primary and all_same, "Не хватает классов")
        require(source == untouched, "Мутация входа")
        print(f"{family}: 8 pairs, 4 probes, repeats, subset order and controls OK")
    reset()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=("dev", "heldout"))
    check(parser.parse_args().split)
