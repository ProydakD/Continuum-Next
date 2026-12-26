"""Слепое обобщение отказов на переименованных мишенях."""
from itertools import product, combinations
import json

from continuum_next.applicability import observation_target


def obstacle(name, state):
    old, wrong_site, anonymous, unchecked, complete, relaxed = state
    site = name + ("-away" if wrong_site else "-here")
    obs = dict(source=name, conditions=site, claim=name)
    if not anonymous:
        obs["version"] = "image-" + name
    seen = {} if unchecked else {(name, site): {"version": "image-" + name}}
    _, reason = observation_target(
        dict(version=name + ("-old" if old else "-now")), dict(id=name, complete_basis=complete),
        obs, seen, version=name + "-now", conditions=name + "-here", strict=not relaxed)
    return reason


axes = "old wrong_site anonymous unchecked complete relaxed".split()
states = list(product((0, 1), repeat=len(axes)))
training = {s: obstacle("donor", s) for s in states if sum(s) <= 1}
truth = {s: obstacle("receiver", s) for s in states}


def matches(rule, state):
    return all(state[i] == value for i, value in rule)


def signature(state):
    for size in range(1, len(state) + 1):
        for rule in combinations(enumerate(state), size):
            if all(reason for s, reason in training.items() if matches(rule, s)):
                return rule


rules = [signature(s) for s in training if training[s]]


def score(block):
    lost = [s for s, why in truth.items() if not why and block(s)]
    return dict(lost=len(lost), first_lost=dict(zip(axes, lost[0])) if lost else None,
                saved=sum(why is not None and block(s) for s, why in truth.items()),
                repeated=sum(why is not None and not block(s) for s, why in truth.items()))


print(json.dumps(dict(train=len(training), tests=len(truth),
                      scars=[{axes[i]: v for i, v in rule} for rule in rules],
                      repeat=score(lambda s: False), ban=score(lambda s: True),
                      exact=score(lambda s: bool(training.get(s))),
                      scar=score(lambda s: any(matches(r, s) for r in rules)))))
