"""Свидетели могут объединяться между сессиями, концы ребра — нет."""
from itertools import combinations, product
import json
from pathlib import Path


def edges(table):
    for bits, value in table.items():
        for i, bit in enumerate(bits):
            if bit == "0":
                other = bits[:i] + "1" + bits[i + 1:]
                if table[other] != value:
                    yield bits, other, value, i


def joins(table, hidden):
    def layer(bit):
        return {k[:hidden] + k[hidden + 1:]: v for k, v in table.items() if k[hidden] == bit}

    a, b = layer("0"), layer("1")
    valid = set(edges(a)) | set(edges(b))
    # Одинаковые исходы удваивают кратность, но не меняют рёбра.
    diff = [k for k in a if a[k] != b[k]]
    weight = 2 ** (len(a) - len(diff))
    bad = 0
    for changes in product([False, True], repeat=len(diff)):
        mixed = a | {k: b[k] for k, take in zip(diff, changes) if take}
        bad += weight * bool(set(edges(mixed)) - valid)
    return dict(false=bad, total=2 ** len(a))


def survival(table):
    # Рёбра одного разворота должны принадлежать каждая своей сессии
    # целиком, не обязательно одной и той же. Включения-исключения.
    pairs = [(a[:2], b[:2]) for a, b in combinations(edges(table), 2)
             if a[3] == b[3] and a[2] != b[2]]
    count = 0
    for size in range(1, len(pairs) + 1):
        for conjunction in combinations(pairs, size):
            groups = {k: k for k in table}
            for pair in conjunction:
                for lo, hi in pair:
                    old, new = groups[hi], groups[lo]
                    groups = {k: new if v == old else v for k, v in groups.items()}
            count += (-1) ** (size + 1) * 2 ** len(set(groups.values()))
    return dict(pairs=len(pairs), kept=count, total=2 ** len(table))


def report(table):
    return dict(joins=[joins(table, i) for i in range(len(next(iter(table))))],
                survival=survival(table))


def read(n):
    return json.loads((Path(__file__).resolve().parents[1] / str(n) / "result.json").read_text("utf-8"))


first = {"".join(str(int(r[k])) for k in ("watch", "moved", "abroad", "complete")):
         int(r["action"] == "use") for r in read(121)["rows"]}
print(json.dumps(dict(single=report(first), chain=report(read(124)["actual"]))))
