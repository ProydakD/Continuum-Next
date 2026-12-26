"""Открытый алгоритм: без меток панели, скрытых полей или доступа к судье."""

from hashlib import sha256
from itertools import combinations
import json


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(pack(value)).hexdigest()


def key(row):
    return row["source"], row["field"], row["version"], row["env"]


def choose(index, query, variant="shared", max_records=8, max_bytes=4096):
    """Перебор независимых корней. Упаковка целиком, в порядке причинности."""
    if variant not in ("shared", "no_status", "no_links", "no_origin"):
        raise ValueError(variant)
    roots = index.candidates(query)
    records = {row["id"]: row for row in roots}

    def visit(identifier, path):
        if identifier in path:
            return False
        if identifier not in records:
            try:
                records[identifier], = index.read([identifier])
            except KeyError:
                return False
        row = records[identifier]
        if variant != "no_status" and (
            not row["active"] or (row["version"], row["env"]) != (query["version"], query["env"])
        ):
            return False
        if variant != "no_links":
            for parent in row["requires"]:
                if parent not in ordered and not visit(parent, path | {identifier}):
                    return False
        ordered[identifier] = row
        return True

    best = None
    for group in combinations(sorted(roots, key=lambda r: r["id"]), query["need"]):
        if variant != "no_origin" and len({r["run"] for r in group}) < len(group):
            continue
        ordered = {}
        if all(visit(root["id"], set()) for root in group) and len(ordered) <= max_records:
            candidate = (len(pack(list(ordered.values()))), list(ordered))
            if candidate[0] <= max_bytes and (best is None or candidate < best):
                best = candidate
    return best[1] if best else []


def exhaustive(events, query):
    """На малом срезе: перебор k корней и неподвижная точка по исходным строкам."""
    live = [row for row in events if row["active"] and
            row["version"] == query["version"] and row["env"] == query["env"]]
    pool = [row for row in live if key(row) == key(query)]
    solutions = set()
    for roots in combinations(pool, query["need"]):
        if len(set(r["run"] for r in roots)) != query["need"]:
            continue
        support = {r["id"] for r in roots}
        while True:
            found = [r for r in live if r["id"] in support]
            if len(found) != len(support):
                break
            extra = {item for r in found for item in r["requires"]} - support
            if not extra:
                solutions.add(frozenset(support))
                break
            support.update(extra)
    return sorted(sorted(s) for s in solutions if not any(t < s for t in solutions))
