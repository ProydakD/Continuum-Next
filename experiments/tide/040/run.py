import json
from itertools import product

from continuum_next.applicability import evaluate

grid = list(product(("prod", "dev"), ("r1", "r2")))


def evaluate_chain(nodes):
    packet = dict(task={}, claims=[], evidence=[])
    signals = []
    for i, (basis, mask) in enumerate(nodes):
        key = f"node{i}"
        packet["claims"].append(dict(id=key, requires=[f"node{i-1}"] if i else [],
                                     state="supported", complete_basis=basis))
        for bit, (env, version) in enumerate(grid):
            if mask & (1 << bit):
                source = f"source{i}_{bit}"
                packet["evidence"].append(dict(id=source, source=source, claim=key, stance="supports",
                                               withdrawal=None, version="build", conditions=env,
                                               project_version=version))
                signals.append(dict(source=source, observed=dict(version="build"),
                                    state="passed", conditions=env))
    return evaluate(packet, strict=True, signals=signals)[key]


def trial():
    modes = list(product((False, True), range(1, 16)))
    singletons = {(basis, bit): evaluate_chain([(basis, 1 << bit)])["targets"]
                  for basis, bit in product((False, True), range(4))}
    passports, raw = {}, {}
    for mode in modes:
        basis, mask = mode
        bits = [i for i in range(4) if mask & (1 << i)]
        passports[mode] = set.union(*(singletons[basis, i] for i in bits))
        raw[mode] = {grid[i] for i in bits}
    errors = {name: [0, 0] for name in ("passport", "marginal", "raw")}
    positives = 0
    for chain in product(modes, repeat=3):
        actual = evaluate_chain(chain)["usable"]
        positives += actual
        marginal = all(set.intersection(*({p[i] for p in passports[node]} for node in chain))
                       for i in (0, 1))
        guesses = dict(marginal=marginal, raw=bool(set.intersection(*(raw[n] for n in chain))),
                       passport=bool(set.intersection(*(passports[n] for n in chain))))
        for method, guess in guesses.items():
            if guess != actual:
                errors[method][int(actual)] += 1
    print(json.dumps(dict(singletons=len(singletons), chains=len(modes) ** 3,
                          positives=positives, fp_fn=errors)))


if __name__ == "__main__":
    trial()
