from collections import Counter
import json
from importlib import import_module

lab = import_module("experiments.tide.041.run")
sessions = lab.collect()
old = [row for name, rows in sessions.items() if name < "272" for row in rows]
new = [row for name, rows in sessions.items() if name >= "272" for row in rows]


def dry(rows):
    for request, result in rows:
        if not (request["history"] or request["policy"]):
            continue
        try:
            after = lab.planning.recommend(**dict(request, history=[], policy=None, snapshot=None, offset=0))
        except ValueError:
            continue
        yield result, after


def unchanged(before, after):
    return {k for k in before if k in after and lab.canonical(before[k]) == lab.canonical(after[k])}


def zoning(pairs):
    stable, changed = Counter(), Counter()
    for before, after in pairs:
        same = unchanged(before, after)
        stable.update(same)
        changed.update(before.keys() - same)
    return set(stable) - set(changed)


def score(pairs, zones):
    counts = Counter(pairs=0, retained=0, stale=0, stable=0, changed=0)
    errors = set()
    for before, after in pairs:
        same = unchanged(before, after)
        kept = zones & before.keys()
        errors.update(kept - same)
        counts.update(pairs=1, retained=len(kept & same), stale=len(kept - same),
                      stable=len(same), changed=len(before) - len(same))
    return dict(counts, errors=sorted(errors))


if __name__ == "__main__":
    train = list(dry(old))
    print(json.dumps(dict(train=len(train), city=score(dry(new), zoning(train)),
                          last=score(dry(new), zoning(train[-1:])))))
