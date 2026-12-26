"""Контроли вне панелей сравнения. Все ответы — только локальные фикстуры."""

import json
from dataclasses import replace

from .meter import require, run_local
from .policy import Lease, digest, encode
from .protocol import assignment, inspect, record, replay, seal
from .series import panel


def invalid_responses(header, ids, body):
    raw = record(header, body)
    ps = body["probabilities"]
    cases = {
        "missing": (None, "missing"),
        "corrupt": (raw.replace(b'"confidence":0.9', b'"confidence":0.7'), "corrupt"),
        "duplicate_key": (raw.replace(b'"choice":', b'"choice":null,"choice":'), "malformed"),
        "nan": (raw.replace(b'"confidence":0.9', b'"confidence":NaN'), "malformed"),
        "denied_tool": (record(header, dict(body, tool="write")), "schema"),
        "unknown": (record(header, dict(body, choice="invalid")), "unknown_id"),
        "low": (record(header, dict(body, confidence=0.1)), "low_confidence"),
        "abstain": (record(header, {"choice": None}), "abstain"),
        "boolean": (record(header, dict(body, confidence=True)), "invalid_confidence"),
    }
    for key in header:
        cases["foreign_" + key] = (record(dict(header, **{key: "x"}), body), "foreign")
    for name, probabilities in (
        ("partial", ps[:1]), ("duplicate", [ps[0], ps[0]]),
        ("range", [dict(ps[0], p=-0.1), dict(ps[1], p=1.1)]),
        ("sum", [dict(ps[0], p=0.3), ps[1]]),
    ):
        cases[name] = (record(header, dict(body, probabilities=probabilities)), "schema")
    for name, (payload, expected) in cases.items():
        result = inspect(payload, header, ids)
        require(result.reason == expected, "wrong fallback: " + name)
        yield name, result


def controls(winner):
    items = panel("dev")
    case = next(c for c in items if c["cell"] == "map" and len(c["visible"]["actions"]) == 2)
    mirror = next(c for c in items if c["pair"] == case["pair"] and c["case"] != case["case"])
    snapshot = case["visible"]
    lease = Lease.issue(snapshot)
    normal = seal(snapshot, lease, winner)
    baseline = run_local(case, normal)
    shadow = seal(snapshot, lease, winner, "shadow")
    # Штатный путь уже завершён; только теперь формируется отдельный ответ.
    require(run_local(case, shadow) == baseline and normal.mode == "off", "shadow changed plan")
    sandbox = replace(shadow, mode="sandbox")
    who = (case["project"], case["case"], "decisions")
    ids = shadow.packet.ids
    other = next(uid for uid in ids if uid != shadow.action)
    header = assignment(*who[:2], shadow.packet, who[2], winner)
    body = dict(choice=other, confidence=0.9, probabilities=[dict(id=k, p=0.5) for k in ids])
    raw = record(header, body)
    consumed = set()
    require(replay(normal, *who, raw, consumed).reason == "skip" and not consumed, "off side effect")
    proposal = replay(shadow, *who, raw, consumed)
    duplicate = replay(sandbox, *who, raw, set(json.loads(encode(sorted(consumed)))))
    require(duplicate.reason == "duplicate", "double receipt")
    restarted = json.loads(encode(case))
    require(run_local(restarted, seal(restarted["visible"], lease, winner)) == baseline,
            "restart changed baseline")
    replayed = replay(replace(shadow, mode="replay"), *who, raw, set())
    require(proposal == replayed and replayed.reason == "accepted", "local replay failed")
    actual = run_local(case, sandbox, replayed)
    require(not actual["result"] and actual["completed"] and actual["total_cost"] == 2
            and actual["facts"] == baseline["facts"], "first probe replaced by completion or advice")
    require(run_local(case, shadow, proposal) == dict(baseline, reason="accepted"), "shadow impact")
    reasons = {}
    for key, advice in invalid_responses(header, ids, body):
        require(run_local(case, sandbox, advice) == dict(baseline, reason=advice.reason), key)
        reasons[key] = advice.reason
    reasons["duplicate_receipt"] = duplicate.reason
    statuses = {}
    leases = dict(expired=replace(lease, now=lease.expires), denied=replace(lease, available=False),
                  revoked=replace(lease, revoked=True), stale=replace(lease, snapshot="stale"),
                  env=replace(lease, env="other"), version=replace(lease, version="other"),
                  dependency=replace(lease, dependencies_ok=False))
    for label, changed in leases.items():
        stopped = run_local(case, sandbox, proposal, changed)
        require(not stopped["log"] and stopped["reason"] == "changed", label)
        statuses[label] = stopped

    blocked = dict(case, visible=dict(snapshot, allowed=False))
    for label, current, local_lease in (
        ("blocked", blocked, Lease.issue(blocked["visible"])),
        ("single", case, replace(lease, denied=(ids[other],))),
    ):
        local = seal(current["visible"], local_lease, winner, "sandbox")
        used = set()
        skipped = replay(local, *who, raw, used)
        result = run_local(current, local, skipped, local_lease)
        require(not used and skipped.reason == "skip" and len(result["log"]) == int(label == "single"),
                "adviser consulted on ineligible input")
        statuses[label] = result
    none = dict(case, visible=dict(snapshot, signal="absent"),
                hidden={"replies": dict.fromkeys(ids.values())})
    statuses["no_useful"] = run_local(none, seal(none["visible"], Lease.issue(none["visible"]), winner))
    require(not statuses["no_useful"]["completed"] and statuses["no_useful"]["total_cost"] == 2,
            "invented measurement")

    # Старая рекомендация была полезна, но теперь ведёт к неверному выбору.
    prior_raw = record(header, dict(body, choice=normal.action))
    prior = replay(sandbox, *who, prior_raw, set())
    reordered = dict(case, visible=dict(snapshot, actions=list(reversed(snapshot["actions"]))))
    for label, current in (("substitution", mirror), ("permutation", reordered), ("ban", blocked)):
        new_view = current["visible"]
        fresh = seal(new_view, Lease.issue(new_view), winner)
        regular = run_local(current, fresh)
        stale = run_local(current, sandbox, prior)
        require(stale == dict(regular, reason="changed"), "stale choice executed")
        require(replay(replace(fresh, mode="replay"), *who, prior_raw, set()).reason in ("foreign", "skip"),
                "replay on changed snapshot")
        if label == "substitution":
            require(regular["action"] != baseline["action"] and regular["result"], "old signal reused")
        if label == "permutation":
            require(regular["action"] == baseline["action"] and regular["cost"] == baseline["cost"],
                    "order dependency")
        statuses[label] = stale
    return dict(project=case["project"], case=case["case"], baseline=baseline, shadow_state=digest(baseline),
                replayed=json.loads(raw), prior=json.loads(prior_raw), sandbox=actual,
                rejections=reasons, races=statuses,
                external_calls=0, policy_side_effects=0)
