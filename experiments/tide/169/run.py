from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show
from itertools import product

twins = import_module("experiments.tide.168.run")


def seating(obj, mask):
    body = wire(obj)
    separate = []
    remaining = []
    for mark, card in zip(mask, body["matches"], strict=True):
        (separate if mark else remaining).append(card)
    body["matches"] = remaining
    return [mask, lab.encode(body), twins.encode({"matches": separate})["matches"]]


def choose(obj):
    variants = (seating(obj, mask) for mask in product((0, 1), repeat=len(obj["matches"])))
    return min(variants, key=size)


def restore(packet):
    mask, body, singles = packet
    obj = lab.decode(body)
    groups = [iter(obj["matches"]), iter(twins.decode({"matches": singles})["matches"])]
    obj["matches"] = [next(groups[i]) for i in mask]
    return obj


if __name__ == "__main__":
    results = []
    for case in twins.plans():
        best = min(map(size, (lab.encode(case), lab.compact_context(case), twins.encode(case))))
        winner = choose(case)
        results.append(dict(best=best, seating=size(winner), layout=winner[0],
                            loss=int(lab.canonical(restore(wire(winner))) != lab.canonical(case))))
    show(dict(results=results))
