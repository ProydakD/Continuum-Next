"""Новые подтверждения — только по действующей карте. Результат пробы моделируется."""
from collections import Counter
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
from test_270_planning import HYPOTHESES, choose, measurement, packet, plan, policy


def previous(target):
    return [measurement(k, k, hit=False) for k in HYPOTHESES if k != target]


def shape(p, label, target):
    o = next(o for o in p["outcomes"] if o["id"] == label)
    return (len(p["hypotheses"]) - len(o["excludes"]), target in o["excludes"])


def imitate():
    memory = set()
    for target in HYPOTHESES:
        before = packet("now", *previous(target))
        advice = choose(before, direct_confirmation=True)
        p = next(p for p in before["experiments"] if p["id"] == advice["recommended"])
        after = packet("now", *previous(target), measurement(target, "new"))
        if choose(after, direct_confirmation=True)["reason"] == "already_confirmed":
            memory.add(shape(p, advice["required_outcome"], target))
    return memory


def trial(target, swap, owner, retired, memory):
    def twin(name):
        p = plan(target, id=name, text="Repeat probe")
        for o, label in zip(p["outcomes"], ("green", "red")):
            o["id"] = label
        p["outcomes"].reverse()
        return p

    names = ["left", "right"]
    twins = list(map(twin, names))
    if swap:
        twins.reverse()
    designs = [plan(k) for k in HYPOTHESES if k != target] + twins
    history = previous(target)
    current = packet("now", *history, designs=designs)
    # Отрицательные пробы исключили всё, кроме одной цели.
    remaining = set(HYPOTHESES)
    for attempt in current["attempts"]:
        p = next(p for p in designs if p["id"] == attempt["experiment"])
        remaining.difference_update(next(o["excludes"] for o in p["outcomes"] if o["id"] == attempt["outcome"]))
    goal, = remaining
    candidates = [(p["id"], o["id"]) for p in designs for o in p["outcomes"]
                  if shape(p, o["id"], goal) in memory]
    assert len(candidates) == 2

    operator = policy()
    operator["bindings"] = [b for b in operator["bindings"] if b["experiment"] != "read-" + target]
    operator["confirmations"] = [] if retired else [
        dict(experiment=names[owner], hypothesis=target, outcome="green")]
    trusted = choose(current, policy=operator, direct_confirmation=True)
    actual = (trusted["recommended"], trusted.get("required_outcome")) if trusted["recommended"] else None
    local_bit = int(twins[1]["id"] == names[owner])  # последняя метка остаётся при отзыве
    picked = dict(blind=candidates[0], bit=candidates[local_bit], full=actual)
    scores = Counter()
    for arm, pair in picked.items():
        if pair is None:
            scores[arm + "_abstain"] += 1
            continue
        entry = measurement(target, "challenge")
        entry[1].update(experiment=pair[0], outcome=pair[1])
        fresh = packet("now", *history, entry, designs=designs)
        answer = choose(fresh, policy=operator, direct_confirmation=True)
        assert not answer["verified"]
        scores[arm + "_attempt"] += 1
        scores[arm + "_confirmed"] += answer["reason"] == "already_confirmed"
    return scores


memory = imitate()
result = {"gesture": sorted(memory)}
for retired in (False, True):
    total = Counter()
    for t, swap, owner in product(HYPOTHESES, (False, True), (0, 1)):
        total.update(trial(t, swap, owner, retired, memory))
    result["retired" if retired else "current"] = total
print(json.dumps(result))
