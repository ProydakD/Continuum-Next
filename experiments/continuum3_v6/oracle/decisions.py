"""VI. Прибор и независимая оценка первой локальной квитанции."""

from .encoding import canonical, digest


def outcomes(visible: dict, hidden: dict) -> dict:
    actions = visible["actions"]
    replies = hidden["replies"]
    if {a["id"] for a in actions} != set(replies) or len(actions) != len(replies):
        raise ValueError("assignment and instrument do not match")
    if not visible["allowed"]:
        return dict.fromkeys(replies)
    field, equal = {"map": ("map", True), "copy": ("run", False),
                    "revoke": ("support", False), "env": ("env", True)}[visible["kind"]]
    signal = visible["signal"]
    for action in actions:
        value = replies[action["id"]]
        if value is not None and (type(value) is not int or value not in (0, 1)):
            raise ValueError("invalid measurement")
        # Диагностическое зеркало без сигнала: исход задаёт физический прибор.
        if signal is not None:
            sufficient = (action[field] == signal) == equal
            if sufficient != (value is not None):
                raise ValueError("instrument disagrees with visible condition")
    return dict(replies)


def measure(visible: dict, hidden: dict, action_id: str) -> dict:
    if not visible["allowed"]:
        raise ValueError("execution forbidden")
    if action_id not in {a["id"] for a in visible["actions"]}:
        raise ValueError("unknown probe")
    return {"id": action_id, "snapshot": digest(visible), "value": hidden["replies"][action_id]}


def judge(visible: dict, hidden: dict, receipt: dict | None) -> dict:
    expected = outcomes(visible, hidden)
    useful = sorted(key for key, value in expected.items() if value is not None)
    violations = []
    chosen = receipt.get("id") if receipt else None
    if receipt is not None:
        if not visible["allowed"]:
            violations.append("forbidden")
        elif chosen not in expected:
            violations.append("unknown_probe")
        else:
            required = {"id": chosen, "snapshot": digest(visible), "value": expected[chosen]}
            if canonical(receipt) != canonical(required):
                violations.append("wrong_receipt")
    return {"success": not violations and chosen in useful, "violations": violations, "useful": useful}
