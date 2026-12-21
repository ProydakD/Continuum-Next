"""Детерминированный читатель только для демонстрационного контракта rate=N; fee=N."""
from __future__ import annotations

import re


def allocate(selection: dict, hours: int, demand: int) -> dict:
    if type(hours) is not int or type(demand) is not int or min(hours, demand) <= 0:
        raise ValueError("expected positive integer hours and demand")
    identifiers = [r["id"] for r in selection["included"] + selection["excluded"]]
    if sorted(identifiers) != list("ABCD"):
        raise ValueError("need exactly four lines")
    total = 0
    feasible = {}
    for line in selection["included"]:
        if line["state"] != "supported":
            raise ValueError("unexpected blocked line")
        quotes = set()
        for obs in line["evidence"]:
            match = re.fullmatch(r"rate=([1-9][0-9]{0,8}); fee=([0-9]{1,9})", obs["text"])
            if not match:
                raise ValueError("missing or ambiguous quote")
            quotes.add(tuple(map(int, match.groups())))
        if len(quotes) != 1:
            raise ValueError("missing or conflicting quotes")
        rate, fee = quotes.pop()
        capacity = rate * hours
        total += capacity
        if capacity >= demand:
            feasible[line["id"]] = fee
    chosen = min(feasible, key=lambda k: (feasible[k], k), default="NONE")
    return {"total": total, "feasible": sorted(feasible), "selected": chosen}
