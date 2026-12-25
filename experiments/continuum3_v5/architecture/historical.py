"""Пересчёт раскрытой таблицы III Transfer4. Не является новым прогоном 2.7.2."""

from collections import defaultdict
import csv
from hashlib import sha256
from pathlib import Path
import sys

from .reference import digest
from .run import write_json


def compare(path):
    branches = defaultdict(dict)
    with path.open(encoding="utf-8", newline="") as file:
        for record in csv.DictReader(file):
            branch = record.pop("branch")
            address = record["project"], int(record["step"])
            if address in branches[branch]:
                raise ValueError(f"duplicate {branch} {address}")
            branches[branch][address] = record
    projects = {p for p, _ in branches["FULL"]}
    expected = {(p, i) for p in projects for i in range(1, 513)}
    if len(projects) != 24 or any(set(branches[name]) != expected for name in ("FULL", "INDEX", "RULES")):
        raise ValueError("incomplete project curves")
    rows = {name: [branches[name][k] for k in sorted(expected)] for name in ("FULL", "INDEX", "RULES")}
    different = {name: [i for i, (a, b) in enumerate(zip(rows["FULL"], rows[name])) if a != b]
                 for name in ("INDEX", "RULES")}
    return dict(input_sha256=sha256(path.read_bytes()).hexdigest(), projects=len(projects),
                equivalence_fields=list(rows["FULL"][0]), ignored=["branch"], rows=len(expected),
                projected_sha256={k: digest(v) for k, v in rows.items()}, unequal_zero_based=different)


if __name__ == "__main__":
    result = compare(Path(sys.argv[1]))
    write_json(Path(sys.argv[2]), result)
    print(result)
    if any(result["unequal_zero_based"].values()):
        raise SystemExit(1)
