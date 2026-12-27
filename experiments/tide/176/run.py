import json
import gzip
from statistics import mean
from pathlib import Path
from itertools import pairwise
from collections import defaultdict


def rows(part, source):
    path = Path("artifacts/cn-next-01/confirmation/study") / part
    with gzip.open(path / (source + ".jsonl.gz")) as stream:
        yield from map(json.loads, stream)


def sequences(part):
    seq = defaultdict(dict)
    for x in rows(part, "truth"):
        seq[x["project"]][x["step"]] = (x["case"], x["refusal"], bool(x["stale"]))
    return seq


pilot = sequences("pilot/common")
length = len(next(iter(pilot.values())))
edges = {(seq[i], seq[j]) for seq in pilot.values() for i, j in pairwise(sorted(seq))}


def score(part):
    paths = sequences(part)
    gain = defaultdict(list)
    mismatch = 0
    for row in rows(part, "pairs"):
        i = row["step"]
        if row["control"] != "note" or i == 1:
            continue
        seq = paths[row["project"]]
        novel = (seq[i-1], seq[i]) not in edges
        mismatch += novel != (i % length == 1)
        gain[novel].append(row["left"]["correct_final"] - row["right"]["correct_final"])
    return dict(new=len(gain[True]), known=len(gain[False]), mismatch=mismatch,
                new_gain=mean(gain[True]), known_gain=mean(gain[False]))


print(json.dumps({mode: score("long/" + mode) for mode in ("common", "own")}))
