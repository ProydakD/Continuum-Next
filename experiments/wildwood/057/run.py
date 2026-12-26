"""Минимальный сценарий алиасов без текстов и имён методов."""
from collections import Counter
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import choose, measurement, packet, plan, policy
from test_271_identity import repeats


def encode(words):
    codes = {}
    return [codes.setdefault(w, len(codes)) if w else None for w in words]


def decode(codes, mode):
    if mode == "one":
        codes = [0 if c is not None else None for c in codes]
    if mode == "distinct":
        codes = [i if c is not None else None for i, c in enumerate(codes)]
    return [None if c is None else f"role{c}" for c in codes]


def cast(texts, methods):
    designs = [plan(h, text=t) for h, t in zip("abc", texts)]
    failures = [measurement(h, h, status="failed") for h in "ab"]
    current = packet("now", *failures, designs=designs)
    mapping = policy()
    mapping["bindings"] = [row | dict(method=m) for row, m in zip(mapping["bindings"], methods) if m]
    return current, mapping


def verdict(stage, retry):
    current, mapping = stage
    answer = choose(current, policy=mapping, retry_failed=retry)
    return repeats(answer), answer["recommended"]


stats = Counter()
for labels, bindings in product(("xxx", "xxy", "xyx", "xyy", "xyz"),
                                ("---", "a-a", "a-b", "aba", "abb", "abc", "-aa", "aaa")):
    text = ["private-label-" + w for w in labels]
    methods = ["private-link-" + w if w != "-" else None for w in bindings]
    original = cast(text, methods)
    capsule = json.dumps([encode(text), encode(methods)])
    assert "private" not in capsule
    copies = {mode: cast(*(decode(group, mode) for group in json.loads(capsule)))
              for mode in ("one", "distinct", "roles")}
    stats["capsules"] += 1
    for retry in (None, ["try-a"], ["try-b"], ["try-a", "try-b"]):
        expected = verdict(original, retry)
        stats["commands"] += 1
        for mode, stage in copies.items():
            actual = verdict(stage, retry)
            stats[mode + "_mismatch"] += expected != actual
            stats[mode + "_lost"] += len(set(actual[0]) - set(expected[0]))
            stats[mode + "_false_release"] += len(set(expected[0]) - set(actual[0]))
print(json.dumps(stats))
