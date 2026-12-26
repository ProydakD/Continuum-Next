from collections import Counter
import csv
from io import StringIO
import json
from pathlib import Path
import re


def variants(rows):
    yield rows
    for i, current in enumerate(rows):
        yield rows[:i] + rows[i + 1:]
        yield rows[i:] + rows[:i]
        yield rows[:i] + [current] + rows[i:]
        for name in sorted(set(rows) | {"новинка"}):
            yield rows[:i] + [name] + rows[i + 1:]


def cancel(reference, exported):
    remaining = list(reference)
    for name in exported:
        if name not in remaining:
            return False
        remaining.remove(name)
    return not remaining


def measure():
    readme = Path("README.md").read_text(encoding="utf-8")
    n = int(re.search(r"в выгрузке сначала (\d+) позиций", readme).group(1))
    registry = ["мел", "бумага", "кисть", "клей"] * (n // 4)
    assert len(registry) == n
    reference = Counter(registry)
    stats = Counter()
    seen = set()
    for variant in variants(registry):
        if tuple(variant) in seen:
            continue
        seen.add(tuple(variant))
        sheet = StringIO()
        csv.writer(sheet).writerows([["item"], *[[item] for item in variant]])
        sheet.seek(0)
        rows = [r["item"] for r in csv.DictReader(sheet)]
        same = cancel(registry, rows)
        residual = reference.copy()
        residual.subtract(rows)
        debt = {k: v for k, v in residual.items() if v}
        rebuilt = Counter(rows)
        rebuilt.update(debt)
        stats["distinct_exports"] += 1
        stats["retained_format"] += list(csv.reader(StringIO(sheet.getvalue())))[0] == ["item"]
        stats["same_composition"] += same
        stats["length_errors"] += (len(rows) == n) != same
        stats["set_errors"] += (set(rows) == set(registry)) != same
        stats["ordered_errors"] += (rows == registry) != same
        stats["quantity_errors"] += (sum(debt.values()) == 0) != (len(rows) == n)
        stats["composition_errors"] += (not debt) != same
        stats["repair_errors"] += not cancel(registry, rebuilt.elements())
    return stats


print(json.dumps(measure()))
