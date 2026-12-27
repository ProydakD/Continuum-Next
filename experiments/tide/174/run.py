from pathlib import Path
import gzip
import json
from collections import defaultdict, Counter

base = Path("artifacts/cn-next-01/confirmation/study")


def study(path):
    projects = defaultdict(list)
    with gzip.open(base / path / "truth.jsonl.gz") as stream:
        for line in stream:
            row = json.loads(line)
            projects[row.pop("project")].append(row)
    literal, scores = set(), Counter()
    failures = 0
    for rows in projects.values():
        rows.sort(key=lambda r: r["step"])
        literal.add(json.dumps(rows, sort_keys=True))
        book = {}

        def translate(row, convert):
            return {**row, **{k: [convert(v) for v in row[k]] for k in ("correct", "stale")}}

        score = [translate(r, lambda v: book.setdefault(v, len(book))) for r in rows]
        scores[json.dumps(score, sort_keys=True)] += 1
        failures += [translate(r, list(book).__getitem__) for r in score] != rows
    return dict(projects=len(projects), literal=len(literal), scores=len(scores),
                largest=max(scores.values()), failures=failures)


print(json.dumps({p: study(p) for p in ("pilot/common", "pilot/own", "long/own")}))
