import json
from itertools import product

from continuum_next.applicability import evaluate


def run(rows, default=True, revision="r2"):
    packet = dict(task=dict(complete_basis=default), claims=[], evidence=[])
    signals = []
    for i, (basis, fresh, match) in enumerate(rows):
        key = str(i)
        packet["claims"].append(dict(id=key, state="supported", complete_basis=basis,
                                     requires=[str(i - 1)] if i else []))
        packet["evidence"].append(dict(id="e" + key, claim=key, stance="supports", withdrawal=None,
                                       source=key, conditions="local", version="build",
                                       project_version=revision if fresh else "old"))
        signals.append(dict(source=key, state="passed", conditions="local",
                            observed=dict(version="build" if match else "changed")))
    return evaluate(packet, version=revision, conditions="local", strict=True,
                    signals=signals)[key]["usable"]


def learn():
    candidates = {"node", "task", "measurement"}
    for default, basis, fresh in product((False, True), repeat=3):
        match = not fresh
        actual = run([(basis, fresh, match)], default, "r1")
        features = dict(node=basis, task=default, measurement=match)
        candidates &= {k for k, v in features.items() if (match if v else fresh) == actual}
    return sorted(candidates)


def trial():
    router = learn()
    scores = {k: [0, 0] for k in ("task", "intersection", "learned")}
    for case in product(list(product((False, True), repeat=3)), repeat=2):
        result = run(case)
        guesses = dict(task=all(m for _, _, m in case),
                       intersection=all(f and m for _, f, m in case),
                       learned=len(router) == 1 and all(
                           m if dict(node=b, task=True, measurement=m)[router[0]] else f
                           for b, f, m in case))
        for model, guess in guesses.items():
            if result != guess:
                scores[model][int(result)] += 1
    print(json.dumps(dict(router=router, cases=64, fp_fn=scores)))


if __name__ == "__main__":
    trial()
