"""Срезы для серии 17; размеры всегда по canonical UTF-8."""
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.compact import compact_context
from continuum_next.demo import scenario, export_scenario
from continuum_next.ledger import canonical


def size(x):
    return len(canonical(x).encode())


def wire(x):
    return json.loads(canonical(x))


def show(x):
    print(canonical(x))


def samples():
    with TemporaryDirectory() as root:
        path = Path(root) / "demo.db"
        first = scenario(path)["task"]["id"]
        second = export_scenario(path)["task"]["id"]
        reader = Store(path, actor="Dana")
        return [reader.context(task_id=first, for_use=True),
                reader.context(task_id=second, for_use=True),
                reader.context("сверка задержка", for_use=True)]


def groups(obj):
    cards = obj["matches"]
    claims = [row for card in cards for row in card["claims"]]
    return cards, claims, [e for row in claims for e in row["evidence"]]


def encode(obj):
    out = deepcopy(obj)
    templates = []
    for rows in groups(out):
        template = {}
        for key in sorted(set.intersection(*(set(row) for row in rows)) if rows else []):
            if key in {"claims", "evidence"}:
                continue
            value, count = Counter(canonical(row[key]) for row in rows).most_common(1)[0]
            if count > 1:
                template[key] = json.loads(value)
                for row in rows:
                    if canonical(row[key]) == value:
                        del row[key]
        templates.append(template)
    return [templates, out]


def decode(packet):
    templates, obj = packet
    for template, rows in zip(templates, groups(obj), strict=True):
        for row in rows:
            for k, v in template.items():
                row.setdefault(k, deepcopy(v))
    return obj


if __name__ == "__main__":
    results = []
    for obj in samples():
        encoded = encode(obj)
        results.append(dict(cards=len(obj["matches"]), native=size(obj), compact=size(compact_context(obj)),
                            template=size(encoded), loss=int(canonical(decode(wire(encoded))) != canonical(obj))))
    show(dict(results=results))
