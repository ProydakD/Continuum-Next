import json
from itertools import product


def score(primary, reserve, early):
    penalty = points = 0
    for first, second in zip(primary, reserve):
        if penalty:
            points += second
            penalty = 0 if second and early else penalty - 1
        else:
            points += first
            if not first:
                penalty = 3
    return points


def compare(pairs):
    result = dict(matches=0, early=0, fixed=0, losses=0, wins=0)
    for first, second in pairs:
        early = score(first, second, True)
        fixed = score(first, second, False)
        result["matches"] += 1
        result["early"] += early
        result["fixed"] += fixed
        result["wins"] += early > fixed
        if early < fixed:
            result["losses"] += 1
            result.setdefault("counterexample", [first, second, early, fixed])
    return result


streams = list(product((0, 1), repeat=6))
recoveries = [s for s in streams if s[0] == 0 and s[-1] and sorted(s) == list(s)]
print(json.dumps(dict(all=compare(product(streams, repeat=2)),
                      recovery=compare(product(recoveries, streams)))))
