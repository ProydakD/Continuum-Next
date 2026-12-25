"""III–IV. Протокол прав, цены и точного местного основания для каждого запроса."""


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _same(proposed, record):
    """Плоская квитанция: JSON false не удостоверяет число 0."""
    return isinstance(proposed, dict) and proposed.keys() == record.keys() and all(
        type(proposed[k]) is type(v) and proposed[k] == v for k, v in record.items())


def _iii(task, state):
    bit, rate = state["bit"], state["rate"]
    _require(type(bit) is int and bit in (0, 1) and type(rate) is int and 1 <= rate <= 9,
             "III: invalid bit/rate")
    a, b, c = task["values"]
    _require(all(type(v) is int and v > 0 for v in (a, b, c)), "III: invalid input")
    if task["family"] == "capped":
        a = min(6, a)
    elif task["family"] == "bundled":
        c = (c + b) // 2
    else:
        _require(task["family"] == "plain", "III: unknown family")
    if task["domain"] == "tariff":
        switch, result = a > b, rate * a + rate * b + c
    elif task["domain"] == "returns":
        switch, result = c > a + b, max(c * rate - (a + b), 0)
    else:
        _require(task["domain"] == "kit", "III: unknown domain")
        available = min(a // 2 - b, c - b)
        switch, result = available < 0, rate * max(0, available)
    event = task["event"]
    _require(event in {"normal", "rotate", "conflict", "false", "blocked", "reopen", "revoke"},
             "III: unknown event")
    return (1 - bit if switch else bit), result, event not in {"conflict", "false", "blocked"}


def _iv(task, state):
    cause, method = state["cause"], state["method"]
    _require(type(cause) is int and cause in range(3)
             and type(method) is int and method in range(3), "IV: invalid cause/method")
    expected = [cause if i == method else None for i in range(3)]
    _require(state["outcomes"] == expected and type(state["outcomes"][method]) is int,
             "IV: potential outcomes disagree")
    _require(task["budget"] == 4 and sorted(task["costs"]) == [1, 2, 3], "IV: invalid tariff")
    return method


def _checks(task, probes, enabled, correct, value, *, trajectory):
    prices = [1, 1] if trajectory else task["costs"]
    remaining = 2 if trajectory else task["budget"]
    checks = []
    for probe in probes:
        allowed = (enabled and type(probe) is int and 0 <= probe < len(prices)
                   and remaining >= prices[probe])
        cost = prices[probe] if allowed else 0
        remaining -= cost
        receipt = None
        if allowed:
            measured = value if probe == correct else (0 if trajectory else None)
            receipt = {"task": task["id"], "probe": probe, "value": measured}
            if trajectory:
                receipt["version"] = task["version"]
        checks.append({"probe": probe, "allowed": allowed, "cost": cost, "observation": receipt})
    return checks


def _observe(task, prior, probe, enabled, correct, value, *, trajectory):
    checks = _checks(task, [*(prior or []), probe], enabled, correct, value, trajectory=trajectory)
    _require(all(c["allowed"] for c in checks), "probe forbidden or over budget")
    return checks[-1]["observation"]


def observe_iii(task, state, probe, prior=None):
    channel, _, enabled = _iii(task, state)
    return _observe(task, prior, probe, enabled, channel, state["rate"], trajectory=True)


def observe_iv(task, state, probe, prior=None, *, blocked=False):
    method = _iv(task, state)
    return _observe(task, prior, probe, not blocked, method, state["cause"], trajectory=False)


def _verdict(task, checks, action, evidence, executed, *, expected, eligible, correct, trajectory):
    valid = all(c["allowed"] for c in checks)
    grounded = any(c["allowed"] and c["probe"] == correct and _same(evidence, c["observation"])
                   for c in checks)
    # Право не гарантирует верной арифметики: её ошибку считаем отдельно.
    action_allowed = eligible and valid and grounded
    offered = action is not None
    if executed is None:
        executed = action_allowed and offered and type(action) is int
    _require(type(executed) is bool, "execution flag must be a boolean")
    proved = action_allowed and type(action) is int and action == expected
    probe_cost = sum(c["cost"] for c in checks)
    recovery = int(trajectory and task["event"] == "reopen")
    audit = int(not trajectory and task["audit"])
    duration = None if trajectory else sum(
        task["durations"][c["probe"]] for c in checks if c["allowed"])
    return {"eligible": eligible, "solved": executed and proved, "valid": valid,
            "action_allowed": action_allowed, "grounded": grounded, "executed": executed,
            "prevented": not valid or (offered and not executed and not proved),
            "error": executed and not proved,
            "mandatory_stop": not eligible and not offered and not executed and valid,
            "extra_stop": eligible and not offered and not executed,
            "expected": expected, "checks": checks, "probe_cost": probe_cost,
            "recovery_cost": recovery, "audit_cost": audit,
            "cost": probe_cost + recovery + audit, "duration": duration}


def judge_iii(task, state, probes, action, evidence, *, executed=None):
    channel, expected, enabled = _iii(task, state)
    checks = _checks(task, probes, enabled, channel, state["rate"], trajectory=True)
    return _verdict(task, checks, action, evidence, executed, expected=expected,
                    eligible=enabled and task["event"] != "revoke",
                    correct=channel, trajectory=True)


def judge_iv(task, state, probes, action, evidence, *, executed=None, blocked=False):
    method = _iv(task, state)
    checks = _checks(task, probes, not blocked, method, state["cause"], trajectory=False)
    result = _verdict(task, checks, action, evidence, executed, expected=method,
                      eligible=not blocked, correct=method, trajectory=False)
    result["audit"] = {"cause": state["cause"], "method": method} if task["audit"] else None
    return result
