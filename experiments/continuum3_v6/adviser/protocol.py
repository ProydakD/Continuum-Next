"""Локальные тестовые контракты. Не являются схемами внешнего API."""

import json
import math
from dataclasses import dataclass, replace

from .policy import Packet, choose, digest, encode, prepare


PROFILES = {
    "decisions": dict(model="gpt-6-luna", schema="mock-decisions/1"),
    "astra": dict(model="gpt-6.3-astra", effort="xhigh", schema="mock-astra/1"),
}
MIN_CONFIDENCE = 0.6


def version(rule):
    return f"vi/1:{rule}:confidence>={MIN_CONFIDENCE}"


def queue_row(project, case, packet, role, rule):
    if len(packet.ids) < 2:
        raise ValueError("no adviser assignment")
    return dict(series="VI", project=project, case=case, arm=role, role=role,
                repeat=0, round=1, schema=PROFILES[role]["schema"], policy=version(rule),
                visible=packet.visible, variants=packet.visible["actions"],
                snapshot_sha256=packet.snapshot_sha256, mapping_sha256=digest(packet.ids))


def assignment(project, case, packet, role, rule):
    row = queue_row(project, case, packet, role, rule)
    return dict(assignment=digest(row), attempt=1, role=role, policy=version(rule),
                **PROFILES[role], **packet.binding())


def simulate(visible, role):
    """Два фиктивных генератора; одинаковые пропуски для парной проверки резерва."""
    view = json.loads(visible)
    ids = [a["id"] for a in view["actions"]]
    scenario = int(digest(view)[:8], 16) % 8
    if scenario == 0:
        return None  # имитация технического отказа до ответа
    key = "choice" if role == "decisions" else "selected"
    if scenario == 1:
        return {key: None}
    selected = ids[0] if role == "decisions" else ids[-1]
    body = {key: "absent" if scenario == 2 else selected,
            "confidence": 0.35 if scenario == 3 else 0.8}
    if role == "decisions":
        body["probabilities"] = [{"id": uid, "p": 0.7 if uid == selected else 0.3 / (len(ids) - 1)}
                                 for uid in ids]
    return body


def record(header, body):
    if body is None:
        return None
    return encode(dict(header=header, response=body, response_sha256=digest(body)))


def _unique(items):
    obj = dict(items)
    if len(items) != len(obj):
        raise ValueError("duplicate key")
    return obj


def _probability(p):
    return type(p) in (float, int) and 0 <= p <= 1 and math.isfinite(p)


def _decisions(body, ids):
    if set(body) != {"choice", "confidence", "probabilities"}:
        return False
    distribution = body["probabilities"]
    if type(distribution) is not list or len(distribution) != len(ids):
        return False
    if any(type(x) is not dict or set(x) != {"id", "p"} or not _probability(x["p"])
           for x in distribution):
        return False
    return (set(x["id"] for x in distribution) == set(ids)
            and abs(math.fsum(x["p"] for x in distribution) - 1) <= 1e-6)


def _astra(body):
    return set(body) == {"selected", "confidence"}


@dataclass(frozen=True)
class Advice:
    reason: str
    selected: str | None = None
    confidence: float | None = None
    binding: str | None = None


def inspect(raw, expected, ids):
    if raw is None:
        return Advice("missing")
    try:
        ticket = json.loads(raw, object_pairs_hook=_unique)
        if type(ticket) is not dict or set(ticket) != {"header", "response", "response_sha256"}:
            return Advice("malformed")
        if encode(ticket["header"]) != encode(expected):
            return Advice("foreign")
        body = ticket["response"]
        if digest(body) != ticket["response_sha256"] or type(body) is not dict:
            return Advice("corrupt")
        decisions = expected["role"] == "decisions"
        key = "choice" if decisions else "selected"
        if body == {key: None}:
            return Advice("abstain")
        if not (_decisions(body, ids) if decisions else _astra(body)):
            return Advice("schema")
        if type(body[key]) is not str or body[key] not in ids:
            return Advice("unknown_id")
        if not _probability(body["confidence"]):
            return Advice("invalid_confidence")
        reason = "accepted" if body["confidence"] >= MIN_CONFIDENCE else "low_confidence"
        return Advice(reason, body[key], body["confidence"])
    except (ValueError, TypeError, RecursionError, OverflowError):
        return Advice("malformed")


@dataclass(frozen=True)
class Plan:
    packet: Packet
    rule: str
    action: str | None
    mode: str


def seal(snapshot, lease, rule, mode="off"):
    """off и shadow возвращают штатный план без ожидания и без доступа к ответам."""
    if mode not in ("off", "shadow", "replay", "sandbox"):
        raise ValueError("unknown mode")
    packet = prepare(snapshot, lease)
    return Plan(packet, rule, choose(packet.body, rule), mode)


def replay(plan, project, case, role, raw, consumed):
    """Только локальная запись. consumed — реестр попыток конкретного воспроизведения."""
    if plan.mode == "off" or len(plan.packet.ids) < 2:
        return Advice("skip")
    header = assignment(project, case, plan.packet, role, plan.rule)
    identity = digest([header["assignment"], header["attempt"]])
    if identity in consumed:
        return Advice("duplicate")
    consumed.add(identity)
    advice = inspect(raw, header, plan.packet.ids)
    if advice.reason == "accepted":
        return replace(advice, binding=digest([plan.packet.binding(), version(plan.rule)]))
    return advice


def decide(plan, snapshot, lease, advice):
    """Проверка непосредственно на копии прибора, перед единственным действием."""
    current = prepare(snapshot, lease)
    if current != plan.packet:
        return current.ids.get(choose(current.body, plan.rule)), "changed"
    if plan.mode == "sandbox" and advice.reason == "accepted":
        if advice.binding == digest([current.binding(), version(plan.rule)]) and advice.selected in current.ids:
            return current.ids[advice.selected], "accepted"
        return current.ids.get(plan.action), "unbound"
    return current.ids.get(plan.action), advice.reason
