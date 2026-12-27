from importlib import import_module
import json

lab = import_module("experiments.tide.094.run")


def mask(pair, i):
    return tuple(0 if idx == i else value for idx, value in enumerate(pair))


def decode(train, first, probe):
    pool = [k for k in train if train[k] == first]
    if len(pool) == 1:
        return pool[0]
    for i in range(2):
        inverse = {train[mask(k, i)]: k for k in pool}
        if len(inverse) == len(pool) and pool:
            return inverse.get(probe(i))
    return None


if __name__ == "__main__":
    past, fresh = lab.samples()
    probes = []

    def ask(pair, i):
        probes.append(i)
        return fresh[mask(pair, i)]

    hits = sum(decode(past, x, lambda i: ask(pair, i)) == pair for pair, x in fresh.items())
    print(json.dumps(dict(hits=hits, cost=len(fresh) + len(probes), double=2*len(fresh), probes=probes)))
