import json
from itertools import permutations, product


def exchanges(want, limit):
    for size in range(2, limit + 1):
        for ring in permutations(range(len(want)), size):
            if ring[0] != min(ring):
                continue
            if all(want[a] == b for a, b in zip(ring, ring[1:] + ring[:1])):
                yield ring


def simulate(limit):
    invitations = successful = waste = repeat = invalid = scenarios = 0
    tasks = range(4)
    for want in product(*[[j for j in tasks if j != i] for i in tasks]):
        scenarios += 1
        contacted = set()
        for ring in exchanges(want, limit):
            invitations += len(ring)
            repeat += len(contacted.intersection(ring))
            contacted.update(ring)
            invalid += sum(ring[(i + 1) % len(ring)] != want[a] for i, a in enumerate(ring))
            if 0 in ring:
                waste += len(ring)
            else:
                successful += len(ring)
    return dict(scenarios=scenarios, unlocked=invitations, repeated=repeat, invalid=invalid,
                unlocked_if_first_refuses=successful, wasted_if_first_refuses=waste)


print(json.dumps({"pairs": simulate(2), "rings": simulate(4)}))
