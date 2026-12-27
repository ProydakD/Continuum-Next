from pathlib import Path
import gzip
import json
from itertools import pairwise
from collections import defaultdict, Counter


def paths(part):
    root = Path("artifacts/cn-next-01/confirmation/study")
    by_project = defaultdict(dict)
    with gzip.open(root / part / "truth.jsonl.gz") as stream:
        for line in stream:
            row = json.loads(line)
            by_project[row["project"]][row["step"]] = (
                row["case"], row["refusal"], bool(row["stale"]))
    return [tuple(seq[i] for i in sorted(seq)) for seq in by_project.values()]


train = paths("pilot/common") + paths("pilot/own")
test = paths("long/own")
known = {s for seq in train for s in seq}
edges = {e for seq in train for e in pairwise(seq)}
counts = Counter(e for seq in test for e in pairwise(seq))
bridges = {e: n for e, n in counts.items() if e not in edges and set(e) <= known}
print(json.dumps(dict(old_edges=sum(n for e, n in counts.items() if e in edges),
                      total=counts.total(), old_states=len(known),
                      new_paths=sum(seq not in train for seq in test),
                      unseen_states=sum(s not in known for seq in test for s in seq),
                      bridges=sum(bridges.values()), example=next(iter(bridges), None))))
