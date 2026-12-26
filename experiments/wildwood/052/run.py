"""Приоритет из переходов между ошибками, без голосов успеха."""
from collections import Counter, defaultdict
from itertools import product, permutations
import json

from continuum_next.applicability import observation_target


def board(name, complete, strict, restrict):
    result = {}
    for key in product((0, 1), repeat=5):
        old, away, anonymous, unchecked, foreign = key
        env = name + str(away)
        source = name + str(foreign)
        task = {"version": str(old), "complete_basis": complete}
        if restrict:
            task["delivery"] = {"sources": {name: name + "0"}}
        obs = dict(source=source, conditions=env, claim=name)
        if not anonymous:
            obs["version"] = name
        measured = {} if unchecked else {(source, env): {"version": name}}
        result[key] = observation_target(task, {"id": name}, obs, measured,
                                         version="0", conditions=name + "0", strict=strict)[1]
    return result


arrows = defaultdict(Counter)
paid = 0
for complete in (False, True):
    errors = board("donor" + str(complete), complete, True, False)
    paid += len(errors)
    for left, right in permutations(errors, 2):
        changed = [(i, b) for i, (a, b) in enumerate(zip(left, right)) if a != b]
        if len(changed) == 1 and errors[left] and errors[right] and errors[left] != errors[right]:
            arrows[errors[left]][changed[0]] += 1


def probe(queue, errors, guided=False):
    remaining = list(queue)
    count = 0
    while remaining:
        key = remaining.pop(0)
        count += 1
        reason = errors[key]
        if not reason:
            return count, True
        if guided and reason in arrows:
            axis, desired = max(arrows[reason], key=arrows[reason].get)
            if key[axis] != desired:
                remaining.sort(key=lambda t: (t[axis] != desired, sum(a != b for a, b in zip(key, t))))
    return count, False


costs = Counter()
lost = 0
by_mode = {}
for complete, restrict in product((False, True), repeat=2):
    errors = board("new", complete, restrict, restrict)
    # Обе политики получателя отличаются от учебных.
    mode = Counter()
    keys = list(errors)
    for shift in range(len(keys)):
        queue = keys[shift:] + keys[:shift]
        tries, found = probe(queue, errors, True)
        wins = list(errors.values()).count(None)
        lost += int(bool(wins) and not found)
        mode.update(dict(guided=tries, ordered=probe(queue, errors)[0],
                         reverse=probe(queue[::-1], errors)[0],
                         random=(len(keys) + 1) / (wins + 1) if wins else len(keys)))
    costs.update(mode)
    by_mode[f"complete={complete} restrict={restrict}"] = mode

print(json.dumps(dict(arrows={r: c.most_common(1) for r, c in arrows.items()}, training=paid,
                      by_mode=by_mode, total=costs, with_training=costs["guided"] + paid, lost=lost)))
