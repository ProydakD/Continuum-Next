"""Виртуальные публикации не попадают в базовую историю."""
from copy import deepcopy
from itertools import combinations, product
import json

from continuum_next.ledger import Ledger


def observation(key, env, version):
    row = dict(kind="evidence", id=key, claim="count", source="export", stance="supports",
               text="measurement", conditions=env)
    if version:
        row["version"] = version
    return row


def portrait(events, questions):
    base = Ledger()
    base.publish([dict(kind="claim", id="count", text="equal"), observation("original", "lab", "r1")],
                 "author", 1)
    for rev, (env, version) in enumerate(events, 2):
        check = dict(kind="verification", target="original", reason="sample", conditions=env, verdict="unavailable")
        if version:
            check.update(version=version, verdict="checked")
        base.publish([check], "reader", rev)
    visible = base.checks.state("original")
    answers = []
    for env, version in questions:
        copy = deepcopy(base)
        copy.publish([observation("late", env, version)], "new", len(events)+2)
        answers.append(copy.checks.state("late") != "stale")
    assert set(base.evidence) == {"original"}
    return visible, answers


def distinguish(rows, cols):
    return {(i, j) for i, j in combinations(range(len(rows)), 2)
            if rows[i][0] == rows[j][0] and any(rows[i][1][k] != rows[j][1][k] for k in cols)}


known = list(product(("lab", "stage"), ("r1", "r2", None)))
held = [(s, v) for s, v in product(("lab", "stage", "new"), ("r1", "r2", None, "r3"))
        if (s, v) not in known]
histories = list(product(known + [("lab", "r3")], repeat=2))
portraits = [portrait(events, known+held) for events in histories]
signatures = [distinguish(portraits, [k]) for k in range(len(known))]
objective = set.union(*signatures)
options = (cols for count in range(len(known)+1) for cols in combinations(range(len(known)), count))
chosen = next(cols for cols in options if set().union(*(signatures[k] for k in cols)) == objective)
unseen = distinguish(portraits, range(len(known), len(known)+len(held)))
ambiguous = unseen - distinguish(portraits, chosen)
example = None
if ambiguous:
    a, b = min(ambiguous)
    example = dict(histories=[histories[a], histories[b]], present=portraits[a][0],
                   differences=[q for i, q in enumerate(held, len(known)) if portraits[a][1][i] != portraits[b][1][i]])
print(json.dumps(dict(histories=len(histories), training_ambiguous=len(objective), heldout_baseline=len(unseen),
                      heldout_remaining=len(ambiguous), probes=[known[k] for k in chosen], counterexample=example)))
