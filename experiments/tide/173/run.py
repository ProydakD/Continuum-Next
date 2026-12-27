import gzip
import json
from pathlib import Path
from collections import defaultdict

root = Path("artifacts/cn-next-01")


def audit(path):
    groups = defaultdict(set)
    steps = defaultdict(set)
    values = set()
    rows = 0
    with gzip.open(root / path / "pairs.jsonl.gz") as stream:
        for line in stream:
            obj = json.loads(line)
            value = json.dumps(obj["left"], sort_keys=True)
            groups[tuple(obj[k] for k in ("project", "step", "repeat", "candidate"))].add(value)
            steps[obj["step"]].add(value)
            values.add(value)
            rows += 1
    return dict(rows=rows, units=len(groups), distinct_left=len(values),
                conflicts=sum(len(s) > 1 for s in groups.values()),
                step_conflicts=sum(len(s) > 1 for s in steps.values()))


print(json.dumps({p: audit(p) for p in ("e5/pilot/common", "replay/pilot/common",
                                       "confirmation/study/long/own")}))
