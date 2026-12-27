from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show
from itertools import permutations

why = import_module("experiments.tide.164.run")


def play(obj, order, close):
    first, tail = why.preview.split(obj)
    rows = lab.groups(lab.decode(wire(first)[1]))[1]
    expected = lab.groups(obj)[1]
    chains = why.chains(obj)
    unseen = set(chains)
    total = size(first)
    loss = 0
    costs = []
    for index in order:
        missing = unseen.intersection(chains[index])
        if missing:
            if close and 2 * sum(size(tail[j]) for j in missing) > sum(size(tail[j]) for j in unseen):
                missing = unseen.copy()
            reply = {str(j): tail[j] for j in missing}
            total += size(["why", index]) + size(reply)
            for key, fields in wire(reply).items():
                rows[int(key)].update(fields)
            unseen -= missing
        loss += sum(expected[j] != rows[j] for j in chains[index])
        costs.append(total)
    return costs[1], costs[-1], loss


if __name__ == "__main__":
    sample = lab.samples()[-1]
    output = {}
    for close in (True, False):
        runs = [play(sample, order, close) for order in permutations(why.chains(sample))]
        output["closing" if close else "demand"] = dict(orders=len(runs), sums=list(map(sum, zip(*runs))))
    show(output)
