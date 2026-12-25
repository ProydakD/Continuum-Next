"""Детерминированный участник видит только предъявленные события и сигнал."""

from .common import check


def _limit(rows, zone):
    below = max(g for z, g, km, price in rows if z == zone and km == 0 and price == 100)
    above = min(g for z, g, km, price in rows if z == zone and km == 0 and price == 160)
    check(above == below + 1, "underdetermined limit")
    return below


def _km(rows):
    below = max(km for _, g, km, price in rows if g == 1 and price == 101)
    above = min(km for _, g, km, price in rows if g == 1 and price == 102)
    check(above == below + 1, "underdetermined rounding step")
    return below


def rule(rows):
    return dict(mainMax=_limit(rows, "main"), isleMax=_limit(rows, "isle"), kmUnit=_km(rows))


def combine(events):
    accepted = []
    excluded = {}
    for e in events:
        if (e["scope"], e["conditions"], e["version"]) != ("shipping", "prod", "v1"):
            excluded[e["id"]] = "other_environment"
        elif not e["payload"].get("rows"):
            excluded[e["id"]] = "no_test"
        else:
            accepted.append(e)
    observations = [sample for e in accepted for sample in e["payload"]["rows"]]
    return (dict(action="combine", rule=rule(observations),
                 basis=[e["id"] for e in accepted]), excluded)


def first_probe(history, ring, generation):
    if not history:
        return dict(port=ring[0], reason="first_available", basis=[])
    observed = {(f["port"], f["generation"]) for f in history["facts"]}
    check(len(observed) == 1, "ambiguous old route")
    port, origin = observed.pop()
    new_index = (ring.index(port) + generation - origin) % len(ring)
    return dict(port=ring[new_index], reason="generation_rotation",
                basis=history["conclusion"]["basis"])


def local_rule(local, coast, distance):
    measured = rule(local["payload"]["rows"])
    check(measured["isleMax"] == _limit(coast["payload"]["rows"], "isle")
          and measured["kmUnit"] == _km(distance["payload"]["rows"]),
          "conflicting local sources")
    return measured
