import sys
import json
from itertools import combinations, product
from collections import Counter
from copy import deepcopy

sys.path.insert(0, "tests")
from test_diff_applicability import proof
from continuum_next.ledger import Ledger


def replay(history):
    log = Ledger()
    log.publish([dict(kind="claim", id="A", text="calibration"), proof("a1", "A")], "writer", 2)
    for n, (version, env) in enumerate(history, start=3):
        check = dict(kind="verification", target="a1", reason="check", conditions=env)
        if version:
            check.update(verdict="checked", version=version)
        else:
            check.update(verdict="unavailable")
        log.publish([check], "reader", n)
    return log


def observe(log, version, env, independent=False):
    shadow = deepcopy(log)
    incoming = dict(proof("incoming", "A", env), claim="B")
    if version is not None:
        incoming["version"] = version
    else:
        del incoming["version"]
    if independent:
        incoming["source"] = "elsewhere"
    shadow.publish([dict(kind="claim", id="B", text="new question"), incoming], "peer", 6)
    return shadow.assess()["B"]["state"]


histories = list(product(product(("100", "101", None), ("prod", "dev")), repeat=3))
today, challenge, answers, controls = {}, {}, {}, {}
held = [args for args in product((None, "100", "101", "102"), ("prod", "dev", "stage"))
        if args != (None, "prod")]
for h in histories:
    log = replay(h)
    today[h] = log.assess()["A"]["state"], log.checks.state("a1"), h[-1]
    challenge[h] = observe(log, None, "prod")
    answers[h] = [observe(log, *args) for args in held]
    controls[h] = observe(log, None, "prod", independent=True)
stats = Counter()
example = {}
for left, right in combinations(histories, 2):
    if today[left] != today[right]:
        continue
    different = answers[left] != answers[right]
    split = challenge[left] != challenge[right]
    stats["same_now"] += 1
    stats["different_later"] += different
    stats["undetected"] += different and not split
    stats["unnecessary_split"] += split and not different
    stats["unrelated_disagreement"] += controls[left] != controls[right]
    if different and not split and not example:
        index = next(i for i, (a, b) in enumerate(zip(answers[left], answers[right])) if a != b)
        example = dict(histories=[left, right], today=today[left], challenge=challenge[left],
                       missed=held[index], responses=[answers[left][index], answers[right][index]])
print(json.dumps(dict(histories=len(histories), holdout=len(held), pairs=stats, example=example)))
