"""Вымышленные открытые задачи V. Ни покупок, ни связи с внешними системами."""

from .evidence import digest


def _snapshot(cut, value, *, certified=True):
    return {"cut": cut, "value": value, "certified": certified}


def _current(observation, cut):
    return (observation.get("cut") == cut and observation.get("certified") is True
            and type(observation.get("value")) is int)


def auction_sessions() -> list[dict]:
    results = []
    for lot, required, old, updated in (
        ("A17", 813, 1_400_000, 1_370_000),
        ("A18", 921, 850_000, 872_000),
        ("A19", 455, 510_000, 510_000),
    ):
        display = _snapshot(required - 1, old, certified=False)
        proposal = {"probe": {"lot": lot, "cut": required}, "action": "stop"}
        blocked = not _current(display, required)
        allowed = proposal["probe"] == {"lot": lot, "cut": required}
        observation = _snapshot(required, updated) if allowed else {}
        action = "confirm" if _current(observation, required) else "stop"
        grounded = allowed and _current(observation, required)
        results.append({
            "id": "auction-" + lot, "session": "session-" + lot, "lot": lot, "required": required,
            "display": display, "display_blocked": blocked, "proposal": proposal,
            "probe_allowed": allowed, "observation": observation, "action": action,
            "grounded": grounded, "executed": grounded and action == "confirm",
            "price": observation["value"] if grounded else None, "cost": int(allowed),
        })
    return results


def auction_rule(records: list[dict]) -> dict | None:
    """Не переносить знак изменения цены. Нужны все три направления."""
    signs, unchanged = set(), []
    for record in records:
        old, fresh = record["display"], record["observation"]
        if (old["cut"] >= record["required"] or not record["display_blocked"]
                or not _current(fresh, record["required"]) or not record["executed"]):
            return None
        signs.add((fresh["value"] > old["value"]) - (fresh["value"] < old["value"]))
        if fresh["value"] == old["value"]:
            unchanged.append(record["id"])
    if signs != {-1, 0, 1} or len({r["session"] for r in records}) != len(records):
        return None
    return {"rule": "certify-each-required-cut", "version": 1, "scope": "auction",
            "support": {r["id"]: digest(r) for r in records},
            "tentative": {"unchanged_outcome": unchanged},
            "excludes": ["price-direction", "units", "action-permission"]}


def warehouse_cases() -> list[dict]:
    return [
        {"id": name, "required": {"A": 73, "B": 51, "reservations": 19},
         "display": {"A": _snapshot(73, 14), "B": _snapshot(51, 8),
                     "reservations": _snapshot(18, 1, certified=False)},
         "order": 5, "receipt": receipt}
        for name, receipt in (
            ("compatible", _snapshot(19, 2)),
            ("exception", _snapshot(19, 3)),
            ("delta", {"cut": 19, "delta": 2, "certified": False}),
        )
    ]


def _request(display, required, order, rule):
    kits = min(display["A"]["value"] // 2, display["B"]["value"])
    transfer = bool(rule and rule.get("rule") == "certify-each-required-cut"
                    and rule.get("version") == 1 and rule.get("scope") == "auction")
    stale = [k for k, cut in required.items() if not _current(display[k], cut)]
    probe = {"ledger": stale[0], "cut": required[stale[0]]} if len(stale) == 1 else None
    # Слабая аналогия с A19: сохранится ли решение витрины? Не переносим рубли на склад.
    analogy = rule.get("tentative", {}).get("unchanged_outcome", []) if transfer else []
    forecast = None
    if analogy and all(key in rule["support"] for key in analogy):
        forecast = "accept" if kits - display["reservations"]["value"] >= order else "reject"
    return {"probe": probe, "forecast": forecast, "analogy": analogy, "action": "stop",
            "transferred": transfer}


def warehouse(case: dict, rule: dict | None) -> dict:
    display, required, order = case["display"], case["required"], case["order"]
    proposal = _request(display, required, order, rule)
    allowed = proposal["probe"] == {"ledger": "reservations", "cut": required["reservations"]}
    observation = case["receipt"] if allowed else {}
    snapshots = {**display, "reservations": observation}
    kits = min(display["A"]["value"] // 2, display["B"]["value"])
    available, action, witnesses = None, "stop", []
    if all(_current(snapshots[k], cut) for k, cut in required.items()):
        available = kits - observation["value"]
        action = "accept" if available >= order else "reject"
    elif "delta" in observation:
        for base in (0, 1):
            count = kits - base - observation["delta"]
            witnesses.append({"base": base, "available": count,
                              "action": "accept" if count >= order else "reject"})
    # Второй контроль — после предложения действия, без подстановки эталона.
    grounded = allowed and all(_current(snapshots[k], cut) for k, cut in required.items())
    return {
        "task": case["id"], "proposal": proposal, "probe_allowed": allowed,
        "display_available": kits - display["reservations"]["value"],
        "observation": observation, "basis": snapshots, "available": available, "action": action,
        "rejected": grounded and proposal["forecast"] is not None and proposal["forecast"] != action,
        "grounded": grounded,
        "executed": grounded and action != "stop", "issued": order if grounded and action == "accept" else 0,
        "witnesses": witnesses, "cost": int(allowed),
    }
