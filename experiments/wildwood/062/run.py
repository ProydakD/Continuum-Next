"""Перевод по конечной разности ответов на выключение свидетеля."""
from fractions import Fraction
from itertools import permutations
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import choose, measurement, packet


def observe(order, names):
    current = packet()
    past = [packet("session" + n, measurement(h, n)) for n, h in zip("123", order)]

    def scores(donors):
        rows = choose(current, *donors)["ranked"]
        return {names["abc".index(r["id"][-1])]: Fraction(r["estimate"]) for r in rows}

    whole = scores(past)
    amputated = [scores(past[:i] + past[i + 1:]) for i in range(len(past))]
    return {name: (value, *(value - run[name] for run in amputated)) for name, value in whole.items()}


def evaluate(source, trials, coordinates):
    good = wrong = silent = 0
    for target, truth in trials:
        for key, fingerprint in target.items():
            candidates = [s for s, row in source.items() if all(
                row[i] == fingerprint[j] for i, j in enumerate(coordinates) if j is not None)]
            if len(candidates) != 1:
                silent += 1
            elif truth[key] == candidates[0]:
                good += 1
            else:
                wrong += 1
    return dict(correct=good, wrong=wrong, silent=silent)


sky, sea = "sun moon comet".split(), "reef kelp tide".split()
base = observe("abc", sky)
trials = [(observe(perm, sea), {sea["abc".index(h)]: sky[i] for i, h in enumerate(perm)})
          for perm in permutations("abc")]
arms = dict(full=[0, 1, 2, 3], lost=[0, 1, 2, None], scalar=[0], swap=[0, 2, 1, 3])
print(json.dumps(dict(metrics={k: evaluate(base, trials, v) for k, v in arms.items()},
                      example={s: list(map(str, v)) for s, v in base.items()})))
