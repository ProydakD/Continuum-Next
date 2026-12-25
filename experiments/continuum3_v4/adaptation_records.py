"""IV. Поэтапная фиксация решения до ответа и автономное чтение платежей."""
from dataclasses import dataclass
import json

from .adaptation_policy import METHODS, Policy
from .evidence import digest, require, wire
from .judge import judge_iv, observe_iv


TRACK = "continuum.transfer/4:IV"


@dataclass
class Step:
    step: int
    task: str
    area: int
    counts: dict
    alerts: list[str]
    method: int
    cause: int | None


class Trace:
    def __init__(self, stream, project, branch, cell, step):
        self.stream = stream
        self.identity = dict(series=TRACK, project=project, branch=branch, cell=cell, step=step)
        self.event_bytes = 0
        self.task = None

    def _line(self, event, value):
        if event == "input":
            self.task = value
            self.identity.update(task=value["id"], input_hash=digest(value))
        return wire(dict(self.identity, event=event, value=value)) + b"\n"

    def write(self, event, value):
        raw = self._line(event, value)
        self.stream.write(raw)
        self.event_bytes += len(raw)
        return value

    def replay(self, event, value):
        raw = self.stream.readline()
        if not raw:
            raise ValueError(f"missing IV assignment/event {self.identity} {event}")
        self.event_bytes += len(raw)
        # Внешние ответы восстанавливаются из квитанций, не из эталона.
        if event in ("input", "measurement", "judge"):
            value = json.loads(raw)["value"]
        require(raw == self._line(event, value),
                f"noncanonical or inconsistent IV assignment/event {event}")
        return value


def _validate(task, checks, action, executed, verdict):
    """Не выдаём ещё одного судью за независимый: здесь сверка сумм и квитанций."""
    audit = verdict["audit"]
    expected = verdict["expected"]
    require(type(expected) is int and expected in METHODS and checks == verdict["checks"],
            "IV probe receipts disagree")
    require(verdict["eligible"] and verdict["valid"] and not verdict["mandatory_stop"],
            "unexpected external prohibition in IV")
    require(verdict["executed"] is executed and verdict["solved"] is (executed and action == expected)
            and verdict["error"] is (executed and action != expected)
            and verdict["extra_stop"] is (not executed and action is None),
            "IV execution or refusal mismatch")
    cost = sum(check["cost"] for check in checks)
    duration = sum(task["durations"][c["probe"]] for c in checks)
    require(cost == verdict["probe_cost"] <= task["budget"] and verdict["duration"] == duration
            and verdict["audit_cost"] == int(task["audit"]) and verdict["recovery_cost"] == 0
            and verdict["cost"] == cost + int(task["audit"]), "IV price or reserve mismatch")
    require(task["audit"] is (audit is not None) and (audit is None or
            (type(audit["cause"]) is int and audit["cause"] in METHODS and audit["method"] == expected)),
            "IV post-decision audit mismatch")
    for check in checks:
        obs = check["observation"]
        hit = check["probe"] == expected
        require(obs["task"] == task["id"] and obs["probe"] == check["probe"]
                and (obs["value"] is not None) == hit
                and (not hit or type(obs["value"]) is int and obs["value"] in METHODS),
                "IV evidence mismatch")


def execute(policy: Policy, task, state, emit) -> Step:
    """Стенд. Ветвь НЕ получает ни state, ни ключ сценария, ни номер шага."""
    task = emit("input", task)
    plan = policy.plan(task)
    emit("proposal", plan)
    remaining = task["budget"]
    probes, checks = [], []
    evidence = None
    for probe in plan["order"]:
        price = task["costs"][probe]
        if price > remaining:
            continue
        emit("request", {"probe": probe, "remaining": remaining})
        allowed = probe in METHODS and probe not in probes and price <= remaining
        emit("permission", {"allowed": allowed, "cost": price})
        require(allowed, "IV unexpected probe refusal")
        observed = observe_iv(task, state, probe, probes) if state is not None else None
        receipt = emit("measurement", observed)
        checks.append(dict(probe=probe, cost=price, allowed=True, observation=receipt))
        probes.append(probe)
        remaining -= price
        if receipt["value"] is not None:
            evidence = receipt
            break
    action = evidence["probe"] if evidence is not None else None
    emit("action", {"method": action, "evidence": evidence})
    allowed = (evidence is not None and evidence["task"] == task["id"]
               and type(evidence["probe"]) is int and evidence["probe"] == probes[-1]
               and type(evidence["value"]) is int and evidence["value"] in METHODS
               and remaining >= 0)
    emit("permission_action", {"allowed": allowed})
    executed = allowed and action is not None
    emit("execution", {"executed": executed, "method": action if executed else None})
    judged = (judge_iv(task, state, probes, action, evidence, executed=executed)
              if state is not None else None)
    verdict = emit("judge", judged)
    _validate(task, checks, action, executed, verdict)
    # Ветка видит только собственную улику и обязательную сверку, не expected.
    change = policy.learn(task, evidence, verdict["audit"])
    emit("journal", change)
    alerts = []
    if plan["previous_tariff"] is not None:
        alerts.append("price")
    if change["rule"]:
        alerts.append("rule")
    tv = change["frequency"]
    if tv and tv["alert"]:
        alerts.append("frequency")
    audit = verdict["audit"]
    cause = audit["cause"] if audit else evidence["value"] if evidence else None
    counts = {k: int(verdict[k]) for k in (
        "eligible", "solved", "mandatory_stop", "extra_stop", "prevented", "error",
        "cost", "probe_cost", "duration", "recovery_cost", "audit_cost")}
    counts.update(assignments=1, probes=len(probes), retries=len(probes) - 1,
                  retry_cost=sum(c["cost"] for c in checks[1:]), audits=int(task["audit"]),
                  missing=0, unsupported=int(action is not None and not verdict["grounded"]),
                  wrong_basis=int(evidence is not None and not verdict["grounded"]),
                  written=int(change["fact"] is not None), read=len(plan["basis"]),
                  rebuilt=int(bool(change["rule"])), reweighted=len(tv["changed"]) if tv else 0,
                  first_hit=int(probes[0] == verdict["expected"]), context_bytes=len(wire(task)),
                  logical_write_bytes=len(wire(change)) if change["fact"] else 0)
    return Step(policy.completed, task["id"], task["area"], counts, alerts,
                verdict["expected"], cause)
