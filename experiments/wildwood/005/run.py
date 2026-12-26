"""В новом чтении используются только позиции смены возможности."""
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import tempfile

from continuum_next import Store
from continuum_next.demo import export_scenario


def extend(path):
    key = export_scenario(path)["task"]["id"]
    store = Store(path, actor="reader")
    store.claim_task(key, expected_revision=7)
    for revision, n in enumerate((16, 15, 16), 8):
        store.verify_source(key, "sample", expected_revision=revision, conditions="local", reason="recount",
                            sha256=sha256(f"items\n{n}\n".encode()).hexdigest())
    return key


def available(tape, first, last):
    start = bisect_right(tape, first)
    return bool(start % 2) and start == bisect_right(tape, last)


def measure(store, key, *, foreign=None, **target):
    ids = ["count", "match", "format"]
    revisions = range(3, 12)
    truth, tape = {}, {name: [] for name in ids}
    for revision in revisions:
        selected = store.select(key, ids, revision=revision, **target)
        truth[revision] = {row["id"] for row in selected["included"]}
        if revision == revisions.start:
            for name in truth[revision]:
                tape[name].append(revision)
        else:
            report = store.task_diff(key, from_revision=revision-1, to_revision=revision,
                                     compare_applicability=True, **target)
            for change in report["applicability_changes"]:
                tape[change["id"]].append(revision)
    score = Counter()
    for a, b in combinations(revisions, 2):
        for name in ids:
            expected = all(name in truth[j] for j in range(a, b+1))
            edges = name in truth[a] and name in truth[b]
            answer = available(tape[name], a, b)
            score["interval_claims"] += 1
            score["continuous"] += expected
            score["wrong"] += expected != answer
            score["edges_wrong"] += expected != edges
            score["format_preserved"] += name == "format" and expected and answer
            if foreign:
                score["foreign_wrong"] += expected != available(foreign[name], a, b)
    return dict(tape=tape, score=score)


with tempfile.TemporaryDirectory() as work:
    path = Path(work) / "export.db"
    key = extend(path)
    reader = Store(path, actor="new")
    base = measure(reader, key, version="v1", conditions="local")
    strict = measure(reader, key, version="v1", conditions="local", strict=True, foreign=base["tape"])
    other = measure(reader, key, version="v1", conditions="stage", foreign=base["tape"])
    print(json.dumps(dict(base=base, strict=strict, other=other)))
