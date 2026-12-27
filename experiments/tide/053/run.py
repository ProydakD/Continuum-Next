import json
from importlib import import_module

base = import_module("experiments.tide.051.run")
from collections import Counter


def answers():
    groups = {}
    for row in base.load("trials"):
        if row["role"] == "read":
            groups.setdefault(base.key(row), {})[row["arm"]] = row["answer"]
    return groups


def freeze(answer):
    return answer["selected"], tuple(sorted(answer["eligible"])), tuple(sorted(answer["sources"]))


def evaluate(predictions):
    actual = {(base.key(row), row["arm"]): row["exact"] for row in base.load("scores")}
    assert actual.keys() == predictions.keys()
    return {method: dict(correct=sum(x[method] == actual[k] for k, x in predictions.items()),
                         false_accept=sum(bool(x[method]) and not actual[k] for k, x in predictions.items()),
                         skipped=sum(x[method] is None for x in predictions.values()))
            for method in next(iter(predictions.values()))}


if __name__ == "__main__":
    predictions = {}
    for key, group in answers().items():
        for arm, answer in group.items():
            peers = Counter(freeze(a) for n, a in group.items() if n != arm)
            vote, count = peers.most_common(1)[0]
            control = group["records" if arm == "table" else "table"]
            predictions[key, arm] = dict(always=True, single=freeze(answer) == freeze(control),
                                         choir=freeze(answer) == vote if count > 2 else None)
    print(json.dumps(evaluate(predictions)))
