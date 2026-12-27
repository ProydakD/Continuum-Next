"""Предварительные назначения машинной ветви. Ключ до оценки не нужен."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from random import Random

from .dialog import ARMS, BUDGET
from .wire import canonical, digest, parse

SEED = 27420261227
CONTROL = "target"
BYTES = (1024, 2048, 4096, 8192)
TOKENS = (4096, BUDGET, 6144)


def read(path):
    rows = [parse(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
    if not rows:
        raise ValueError(f"Пустой вход: {path}")
    return rows


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(map(canonical, obj)) if path.suffix == ".jsonl" else canonical(obj)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def graphs(split):
    rows = read(Path("corpus/oracle") / split / "c_graphs.jsonl")
    keys = {(r["family"], r["event"]) for r in rows}
    if len(keys) != len(rows) or any(row["split"] != split for row in rows):
        raise ValueError("Повтор или смешение частей корпуса")
    return sorted(rows, key=lambda row: (row["family"], row["event"]))


def blocks(rows):
    by_family = defaultdict(list)
    for row in rows:
        by_family[row["family"]].append(row)
    for family, group in by_family.items():
        if len(group) != 8:
            raise ValueError(f"Ожидался блок из восьми целей: {family}")
        yield group


def plan(rows):
    rng = Random(SEED)
    assignments = []
    for group in blocks(rows):
        batches = [("bytes", b, [r]) for b in BYTES for r in group]
        batches += [("estimate", b, group) for b in TOKENS]
        for scenario in ("late", "known"):
            for unit, budget, batch in batches:
                first = batch[0]
                arms = list(ARMS)
                rng.shuffle(arms)
                for pos, arm in enumerate(arms):
                    entry = dict(track="C", split=first["split"], family=first["family"],
                                 events=[r["event"] for r in batch], scenario=scenario, repeat="1",
                                 unit=unit, budget=budget, arm=arm, input_hash=digest(batch))
                    entry["session_id"] = "machine-" + digest(entry)[:20]
                    assignments.append(dict(entry, order=pos + 1))
    return assignments


def pairs(rows):
    return [dict(family=r["family"], event=r["event"], repeat="1") for r in rows]


def register(split):
    rows = graphs(split)
    save = Path("registration")
    for suffix, obj in (("machines", plan(rows)), ("pairs", pairs(rows))):
        path = save / f"C-{split}-{suffix}.jsonl"
        if path.exists() and read(path) != obj:
            raise ValueError(f"План уже существует и отличается: {path}")
        if not path.exists():
            write(path, obj)


def load_plan(split):
    rows = graphs(split)
    assignments = read(f"registration/C-{split}-machines.jsonl")
    if assignments != plan(rows) or read(f"registration/C-{split}-pairs.jsonl") != pairs(rows):
        raise ValueError("Не совпадают план, порядок или вход")
    by_key = {(r["family"], r["event"]): r for r in rows}
    return [(a, [by_key[a["family"], e] for e in a["events"]]) for a in assignments]
