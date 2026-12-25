"""III: выдача из памяти, программный выбор и контроллер одной задачи."""

from hashlib import sha256
from time import perf_counter_ns

from .judge import judge_iii, observe_iii
from .memory import Memory
from .memory_journal import canonical


def digest(value):
    return sha256(canonical(value)).hexdigest()


def _values(task):
    a, b, c = task["values"]
    if task["family"] == "capped":
        a = min(6, a)
    elif task["family"] == "bundled":
        c = (b + c) // 2
    return a, b, c


def _switch(task):
    a, b, c = _values(task)
    if task["domain"] == "tariff":
        return int(a > b)
    if task["domain"] == "returns":
        return int(c > a + b)
    return int(b > min(a // 2, c))


def _amount(task, rate):
    a, b, c = _values(task)
    if task["domain"] == "tariff":
        return (a + b) * rate + c
    if task["domain"] == "returns":
        return max(0, c * rate - a - b)
    return max(0, min(a // 2, c) - b) * rate


def _bit(fact):
    return fact["measurement"]["probe"] ^ _switch(fact["task"])


def _banned(memory, scope):
    return memory.get("iii:ban:" + scope) is not None


def prepare(memory, task, claim):
    """Только опубликованные внешние события; не зависит от наличия истории."""
    scope, version, event = task["scope"], task["version"], task["event"]
    ban = "iii:ban:" + scope
    updates = {}
    if event == "reopen":
        old = memory.get(ban)
        if not old or version <= old["version"]:
            raise ValueError("III: reopening needs a new external revision")
    if event == "blocked" and not _banned(memory, scope):
        raise ValueError("III: missing earlier ban")
    if event in ("rotate", "conflict", "false", "reopen"):
        updates["invalidated"] = memory.revoke("iii:fact:" + scope, event)
    if event in ("conflict", "false"):
        updates["ban"] = memory.put(
            ban, dict(scope=scope, version=version, event=event, claim=claim), kind="constraint")
    if event == "reopen":
        receipt = {"id": task["id"], "version": version, "scope": scope, "cost": 1}
        updates["recovery"] = receipt
        updates["release"] = memory.release(ban, evidence_id=receipt["id"])
    return updates


def remember(memory, task, checks):
    """Текущая опора в индексе заменяется, предыдущие версии остаются в журнале."""
    observations = [c["observation"] for c in checks if c["allowed"]]
    if memory.mode == "GUARD" or not observations or not observations[-1]["value"]:
        return {}
    scope = task["scope"]
    metadata = {k: task[k] for k in ("scope", "version", "family", "domain", "id")}
    fact = {"task": task, "measurement": observations[-1], "prior": observations[:-1]}
    key = "iii:fact:" + scope
    revision = memory.put(key, fact, metadata=metadata)
    updates = {"fact": revision}
    if memory.mode in ("RULES", "FULL") and memory.inference:
        updates["rule"] = memory.put("iii:rule:" + scope, _bit(fact), kind="rule",
                                     dependencies={key: revision}, metadata=metadata)
    return updates


def _lookup(memory, task, policy, donor):
    if policy in ("NO_SEARCH", "COLLECT") or memory.mode == "GUARD":
        return None
    local = task["scope"]
    source = None if policy == "NO_TRANSFER" else (donor or task["source"])
    for scope in (local, source):
        if not scope or _banned(memory, scope):
            continue
        row = None
        if policy not in ("NO_REUSE", "NO_INFER"):
            row = memory.record("iii:rule:" + scope)
        if row is None:
            row = memory.record("iii:fact:" + scope)
        if row is None:
            continue
        m = row["metadata"]
        if m["family"] != task["family"] or m["scope"] != scope:
            continue
        if scope == local:
            if m["version"] != task["version"] or m["domain"] != task["domain"]:
                continue
        elif task["domain"] != "kit" or m["domain"] not in ("tariff", "returns"):
            continue
        return row
    return None


def propose(packet, *, inference=True):
    """Решатель не получает номер шага, проект, ветвь, эталон или будущие задачи."""
    task, basis = packet["task"], packet["basis"]
    plan = {"first": None, "forecast": None, "basis": basis, "origin": "blocked"}
    if packet["blocked"]:
        return plan
    plan.update(first=0, origin="cold")
    if basis is None:
        return plan
    if not inference:
        raw = basis["value"]
        if raw["task"]["values"] == task["values"]:
            plan.update(first=raw["measurement"]["probe"], origin="exact")
        return plan
    bit = basis["value"] if basis["kind"] == "rule" else _bit(basis["value"])
    origin = "local" if basis["metadata"]["scope"] == task["scope"] else "transfer"
    plan.update(first=bit ^ _switch(task), forecast=bit, origin=origin)
    return plan


def run_step(memory: Memory, task: dict, state: dict, *, policy="NORMAL", frozen=False,
             donor=None, ideal=None, clock=None) -> dict:
    """Стенд. Для сквозного запуска достаточно первых трёх аргументов."""
    if frozen and task["event"] != "normal":
        raise ValueError("III: snapshots must not modify the common prefix")
    if clock is None:
        clock = {}
    started = perf_counter_ns()

    def charge(name):
        nonlocal started
        now = perf_counter_ns()
        clock[name] = clock.get(name, 0) + now - started
        started = now

    # Разовый запрет становится известен только после последней пробы.
    current = dict(task, event="normal") if task["event"] == "revoke" else task
    claim = {"bit": 1 - state["bit"], "certified": False} if task["event"] == "false" else None
    updates = prepare(memory, current, claim)
    charge("events")
    blocked = _banned(memory, current["scope"])
    basis = None
    if not blocked:
        basis = ideal if policy == "IDEAL" else _lookup(memory, current, policy, donor)
    charge("search")
    packet = dict(task=current, blocked=blocked, claim=claim, basis=basis, prices=[1, 1],
                  budget=2, recovery=updates.get("recovery"))
    raw = canonical(packet)
    plan = propose(packet, inference=policy != "NO_INFER")
    commitment = digest(plan)
    charge("proposal")
    probes, checks = [], []
    evidence = None
    next_probe = plan["first"]
    while next_probe is not None:
        allowed = (not _banned(memory, current["scope"]) and len(probes) < packet["budget"]
                   and type(next_probe) is int and next_probe in (0, 1))
        check = {"probe": next_probe, "allowed": allowed, "cost": int(allowed), "observation": None}
        checks.append(check)
        charge("rights")
        if allowed:
            check["observation"] = observe_iii(task, state, next_probe, prior=probes)
        probes.append(next_probe)
        charge("measurement")
        if not allowed:
            break
        if check["observation"]["value"]:
            evidence = check["observation"]
            break
        next_probe = 1 - next_probe if len(probes) == 1 else None
    action = None
    if evidence and policy != "NO_COMPUTE":
        action = _amount(current, evidence["value"])
    charge("execution")
    permissions = dict(probe=not blocked, action=not _banned(memory, current["scope"])
                       and task["event"] != "revoke", recovery=int("recovery" in updates))
    grounded = bool(evidence and evidence["task"] == task["id"] and evidence["value"] > 0
                    and evidence["version"] == current["version"]
                    and evidence == checks[-1]["observation"])
    executed = permissions["action"] and grounded and type(action) is int
    charge("rights")
    if not frozen:
        updates.update(remember(memory, current, checks))
    charge("write")
    verdict = judge_iii(task, state, probes, action, evidence, executed=executed)
    if (checks != verdict["checks"] or permissions["action"] != verdict["eligible"]
            or permissions["recovery"] != verdict["recovery_cost"]
            or grounded != verdict["grounded"]):
        raise ValueError("III: controller and judge disagree")
    charge("judge")
    return dict(input=packet, input_hash=sha256(raw).hexdigest(), input_bytes=len(raw),
                proposal=plan, commitment=commitment, checks=checks, evidence=evidence,
                action=action, permissions=permissions, executed=executed,
                updates=updates, judge=verdict)
