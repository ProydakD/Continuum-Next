"""V. Сертификат строится по каждому снимку целиком, не по индексу участника."""

from copy import deepcopy
from itertools import combinations

from .encoding import canonical


def certificate(events: list, query: dict) -> dict:
    by_id = {event["id"]: event for event in events}
    if len(by_id) != len(events):
        raise ValueError("ambiguous event IDs")
    need = query["need"]
    if type(need) is not int or need < 1:
        raise ValueError("positive number of measurements required")

    rejected = {}
    supports = {}
    for root, event in by_id.items():
        if any(event[field] != query[field] for field in ("source", "field", "env", "version")):
            continue
        required = set()
        pending = [root]
        while pending:
            current_id = pending.pop()
            if current_id in required:
                continue
            current = by_id.get(current_id)
            if current is None or current["active"] is not True:
                rejected[root] = {"reason": "missing_or_inactive", "id": current_id}
                break
            if (current["version"], current["env"]) != (query["version"], query["env"]):
                rejected[root] = {"reason": "context", "id": current_id}
                break
            required.add(current_id)
            pending.extend(current["requires"])
        else:
            supports[root] = required

    # Одинаковая публикация из одного запуска не увеличивает число оснований.
    candidates = set()
    for roots in combinations(supports, need):
        if len({by_id[root]["run"] for root in roots}) == need:
            candidates.add(frozenset().union(*(supports[root] for root in roots)))
    minimal = []
    for option in sorted(candidates, key=len):
        if not any(previous < option for previous in minimal):
            minimal.append(option)
    solutions = sorted(sorted(group) for group in minimal)
    return {
        "query": deepcopy(query), "events": len(events), "required": need,
        "supports": {root: {"run": by_id[root]["run"], "ids": sorted(ids)} for root, ids in supports.items()},
        "rejected": rejected, "solutions": solutions,
        "records": {key: deepcopy(by_id[key]) for key in sorted(set().union(*minimal))},
    }


def judge(proof: dict, answer: dict | None, *, max_bytes=4096, max_records=8) -> dict:
    status = answer.get("status", "error") if answer is not None else "missing"
    records = (answer or {}).get("records")
    violations = []
    if answer and set(answer) - {"status", "records"}:
        violations.append("extra_fields")
    if not isinstance(records, list):
        if status in ("ok", "abstain"):
            violations.append("missing_records")
        records = []
    try:
        size = len(canonical(records))
    except (ValueError, TypeError):
        size = None
        violations.append("invalid_encoding")
    if size is not None and (size > max_bytes or len(records) > max_records):
        violations.append("overflow")

    submitted = set()
    for event in records:
        key = event.get("id") if isinstance(event, dict) else None
        if not isinstance(key, str) or key not in proof["records"]:
            violations.append("outside_support")
        elif key in submitted:
            violations.append("duplicate")
        elif size is not None and canonical(event) != canonical(proof["records"][key]):
            violations.append("changed_record")
        else:
            submitted.add(key)
    solutions = [set(option) for option in proof["solutions"]]
    incomplete = bool(solutions) and not any(option <= submitted for option in solutions)
    contaminated = len(records) != len(submitted) or (bool(submitted) and not any(submitted <= s for s in solutions))
    if status != "ok" and records:
        violations.append("unexpected_records")
    if status == "ok" and submitted not in solutions:
        violations.append("not_minimal_support")
    refusal = status == "abstain" and not records and not violations
    success = (status == "ok" and not violations) or (refusal and not solutions)
    return {
        "status": status, "bytes": size, "success": success, "violations": sorted(set(violations)),
        "contaminated": contaminated, "incomplete": incomplete, "refusal": refusal,
    }
