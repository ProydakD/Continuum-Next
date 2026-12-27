import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.store import ConflictError
from importlib import import_module
from itertools import product

performance = import_module("experiments.tide.008.run").performance


def votes(histories, prefix, width):
    k = min(width, len(prefix))
    return {row[i] for row in histories for i in range(k, len(row))
            if row[i-k:i] == prefix[-k:]}


def evaluate(train, test, width):
    n = offered = wrong = 0
    for row in test:
        for i in range(1, len(row)):
            n += 1
            choices = votes(train, row[:i], width)
            if len(choices) == 1:
                offered += 1
                wrong += row[i] not in choices
    return dict(n=n, offered=offered, wrong=wrong)


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        store = Store(Path(d) / "trial.db", actor="writer")
        old = ["CPCF", "CRF", "CFOCF", "CKF"]
        train = [performance(store, score) for score in old]
        test = [performance(store, score) for a, b, c in product(["C", "CR", "CK"], ["P", "FO"], ["C", "CR", "CK"])
                if (score := a+b+c+"F") not in old]
        print(json.dumps(dict(histories=len(test), last=evaluate(train, test, 1),
                              prefix=evaluate(train, test, 100))))
