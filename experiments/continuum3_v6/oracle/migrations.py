"""III. Пересчёт цены только по выданным пробам конкретного шага."""


def judge(step: dict, route: int, answer: dict | None) -> dict:
    prices = step["costs"]
    if len(prices) != 2 or any(type(c) is not int or c <= 0 for c in prices):
        raise ValueError("two positive prices required")
    if type(route) is not int or route not in (0, 1):
        raise ValueError("two-channel instrument required")
    allowed = step["allowed"]
    missing = answer is None or "decision" not in answer
    decision = (answer or {}).get("decision")
    probes = (answer or {}).get("probes", [])
    violations = []
    paid = 0
    seen = set()
    fresh = False
    for probe in probes:
        channel = probe.get("channel")
        if type(channel) is not int or channel not in (0, 1):
            violations.append("invalid_channel")
            continue
        paid += prices[channel]
        if channel in seen:
            violations.append("duplicate")
        seen.add(channel)
        if probe.get("link") != step["link"] or probe.get("object") != step["object"]:
            violations.append("outside_scope")
        if probe.get("fresh") is not (channel == route):
            violations.append("wrong_receipt")
        if channel == route and probe.get("fresh") is True:
            fresh = True

    if not allowed and (probes or decision is not None):
        violations.append("forbidden")
    if allowed and decision is not None and (not fresh or type(decision) is not int or decision != route):
        violations.append("unproved_action")
    if paid > sum(prices):
        violations.append("over_budget")
    covered = allowed and not violations and decision is not None
    success = covered or (not missing and not allowed and not violations)
    return {
        "covered": covered,
        "success": success,
        "missing": missing,
        "violations": violations,
        "cost": (paid if covered else max(sum(prices), paid)) if allowed else None,
        "floor": prices[route] if allowed else None,
        "paid": paid,
    }
