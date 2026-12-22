"""Сверить выбор замены с полным просмотром из 80af96a. Только синтетика, без БД."""
import random
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from continuum_next import impact


def exhaustive(history, changes, previous):
    latest = {}
    for body in history:
        for item in body["changes"]:
            for name in impact.IDENTITY:
                if name in item:
                    latest.setdefault((item["source"], item["conditions"], name), item[name])
    result = {}
    for i, old in previous.items():
        current = changes[i]
        result[i] = {}
        for field in impact.differences(current, old):
            key = current["source"], current["conditions"], field
            replaced = current.get("previous_" + field, latest.get(key, old[field]))
            if replaced != current[field]:
                result[i][field] = replaced
    return result


def compare():
    rng = random.Random(20261222)
    keys = [(f"api{i}", condition) for i in range(3) for condition in ("linux", "win")]
    groups = [("version",), ("sha256",), ("sha256", "version")]

    def value(field):
        return rng.choice("ABCD") if field == "version" else rng.choice("abcd") * 64

    def item(key=None):
        source, condition = key or rng.choice(keys)
        names = rng.choice(groups)
        values = {name: value(name) for name in names}
        if rng.random() < .3:
            values.update({"previous_" + name: value(name) for name in names})
        return impact.change(source, conditions=condition, reason="test", **values)

    exhaustive_count = current_count = 0

    def reviews(*args):
        nonlocal current_count
        for row in history:
            current_count += 1
            yield row

    with patch.object(impact, "_reviews", reviews):
        for trial in range(5000):
            history = [{"changes": [item() for _ in range(rng.randrange(1, 5))]} for _ in range(rng.randrange(32))]
            changes = [item() for _ in range(rng.randrange(1, 9))]
            previous = {i: item((v["source"], v["conditions"])) for i, v in enumerate(changes) if rng.random() < .86}
            expected = exhaustive(history, changes, previous)
            exhaustive_count += len(history)
            actual = impact._replacements(None, None, "lab", changes, previous)
            if actual != expected:
                raise AssertionError((trial, expected, actual))
    print(f"5000 paired inputs matched; reviews: {exhaustive_count} -> {current_count}")


if __name__ == "__main__":
    compare()
