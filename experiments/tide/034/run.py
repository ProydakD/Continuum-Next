import json
import runpy
from pathlib import Path

parallel = runpy.run_path(str(Path(__file__).parents[1] / "033/run.py"))["parallel"]

gold = dict(task="task_id", ids="claim_ids", at="revision", rev="expected_revision",
            before="before_seq", ignore_case="case_sensitive", no_archive="include_archive")
rows = [(n, a - b, b - a) for n, a, b in parallel()]
results = {}
for strategy in ("word", "country"):
    correct, errors = [], []
    for held, left, right in rows:
        for x in sorted(left):
            origin = {n for n, a, _ in rows if n != held and x in a}
            if strategy == "word":
                matches = {y for y in right if x in y.split("_")}
            else:
                matches = {y for y in right if origin and
                           origin == {n for n, _, b in rows if n != held and y in b}}
            if len(matches) == 1:
                y = next(iter(matches))
                (correct if gold.get(x) == y else errors).append([held, x, y])
    results[strategy] = dict(correct=len(correct), errors=errors,
                             covered=sorted({x for _, x, _ in correct}))
print(json.dumps(results))
