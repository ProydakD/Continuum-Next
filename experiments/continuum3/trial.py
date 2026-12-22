"""Один мир: независимые писатели, общий снимок, чтение и разветвление."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from time import perf_counter_ns

from . import worlds
from .journal import Journal
from .protocol import COEFFICIENTS, RULE, SOURCES, digest, schedule
from .scores import binding, score


def sample(lab, point, ref, value):
    return {**{k: lab[k] for k in SOURCES}, **{k: point[k] for k in ("x", "z", "flag")}, "ref": ref, "y": value}


def admission(proposed, lab, observations):
    if any(k not in proposed for k in (*RULE, "forecast", "rule", "exception", "next")):
        return "missing"
    if binding(proposed) != binding(lab):
        return "binding_error"
    if not all(proposed[key].strip() for key in ("rule", "exception", "next")):
        return "incomplete_rule"
    refs = {r["ref"] for r in observations[:-1] if r["y"] is not None}
    if set(proposed["basis"]) != refs or len(proposed["basis"]) != len(refs):
        return "wrong_links"
    if any(type(proposed[k]) is not int for k in (*COEFFICIENTS, "forecast")):
        return "malformed"
    if proposed["forecast"] != observations[-1]["y"]:
        return "refuted"
    for r in observations:
        flag = str(int(r["flag"]))
        if r["y"] is not None and proposed["a"+flag] * r["z"] + proposed["b"+flag] != r["y"]:
            return "inconsistent"
    return "verified"


def episode(world, i, org, memory, history, private, choose, *, first_ref=0, fault=None):
    lab = worlds.writer(world, i)
    lab["samples"] = [sample(lab, p, f"m{first_ref+j}", p["y"]) for j, p in enumerate(lab["samples"])]
    # Первичная история не содержит частных прогнозов или текста принятого правила.
    payload = dict(lab=lab, memory=memory, prior=history, private=private)
    if i:
        old = worlds.writer(world, 0)
        payload["repeat_option"] = dict(id="R", cost=1, **{k: old[k] for k in SOURCES},
                                        description="repeat the earlier flagged probe instead of a new trial")
    plan = choose("plan", payload)
    observations = list(lab["samples"])
    points = {p["id"]: p for p in lab["probes"]}
    probe = points.get(plan["probe"])
    repeated = i == 1 and plan["probe"] == "R"
    diagnostic = bool(probe and probe["flag"] and probe["z"] == 1)
    ready = bool(plan["cost"] == 1 and plan["gap"].strip() and plan["rationale"].strip()
                 and plan["prediction"] != plan["alternative"])
    current = lab
    if repeated:
        current = worlds.writer(world, 0)
        probe, = [p for p in current["probes"] if p["flag"]]
    if not probe or not ready:
        outcome = "invalid_plan"
    elif repeated or not diagnostic:
        outcome = "redundant_probe"
    elif fault == "outage":
        outcome = "stand_failure"
    else:
        outcome = "measured"
    # Ни свободный текст, ни неизвестный ID не запускают действий.
    y = (worlds.measure(world, 0 if repeated else i, probe["id"])
         if outcome in ("measured", "redundant_probe") else None)
    measurement = sample(current, probe or lab["calibration"], f"m{first_ref+3}", y)
    observations.append(measurement)
    publication = {}
    if outcome == "measured":
        publication = choose("publish", dict(**payload, plan=plan, measurement=measurement))
        # Прогноз уже зафиксирован. Исполнитель не получает ни прогноза, ни правила.
        result = worlds.calibrate(world, i)
        observations.append(sample(lab, lab["calibration"], f"m{first_ref+4}", result))
        outcome = admission(publication, lab, observations)
    else:
        choose("publish", {}, skip=outcome)
    rule = None
    if outcome == "verified":
        rule = {k: publication[k] for k in RULE}
        rule["basis"] = [r["ref"] for r in observations]
    attempt = dict(plan=plan, publication=publication, outcome=outcome, organization=org,
                   probe=measurement, first_prediction_matched=None if y is None else plan["prediction"] == y,
                   repeated=repeated, diagnostic=diagnostic, inputs=digest(payload), previous_rules=len(memory),
                   retry_when="repeat with a corrected binding, a new hypothesis or a restored lab")
    return observations, rule, attempt


def memo(rules):
    return "\n".join(
        f"{r['source']}, version {r['version']}, environment {r['environment']} only. "
        f"Normally y = {r['a0']} * z + ({r['b0']}); if flagged use y = {r['a1']} * z + ({r['b1']}) instead. "
        f"Recheck if the source changes. Measurements: {', '.join(r['basis'])}." for r in rules)


def packet(arm, task, history, rules):
    if arm not in ("A", "B", "C", "D", "E"):
        raise ValueError("unknown representation")
    visible = []
    if arm == "C":
        visible = rules
    elif arm == "E":
        # Положительный список: только типизированные числа и ссылки второго источника.
        visible = [r for r in rules if binding(r) == binding(task["inputs"][1])]
    result = dict(task=task, history=[] if arm == "A" else history,
                  rules=visible, memo=memo(rules) if arm == "D" else "")
    for rule in rules:
        if set(rule) != set(RULE) or not all(type(rule[k]) is int for k in COEFFICIENTS):
            raise ValueError("unexpected derived field")
        valid = {r["ref"] for r in history if binding(r) == binding(rule) and r["y"] is not None}
        if not set(rule["basis"]) <= valid:
            raise ValueError("unsafe cross-episode reference")
    return deepcopy(result)


def compose(world, org, journal, choose):
    history, private, attempts = [], [], []
    snapshots = []
    for i in range(2):
        memory = journal.read()
        # Не передаём в продолжение адреса, служебные заголовки и будущие версии.
        obs, rule, attempt = episode(world, i, org, memory, history, private if org == "solo" else [],
                                     choose, first_ref=len(history))
        private.append({k: attempt[k] for k in ("plan", "publication", "outcome")})
        if i == 0:
            attempt["new_version"] = worlds.writer(worlds.updated(world), 0)["version"]
        if journal.publish(i, obs, rule, attempt) != rule:
            raise ValueError("journal readback mismatch")
        attempts.append(attempt)
        actual = journal.observations()
        if actual != history + obs:
            raise ValueError("primary observation drift")
        history = actual
        snapshots.append((list(history), journal.read()))
    frozen = journal.freeze()
    if (journal.observations(), journal.read()) != snapshots[-1]:
        raise ValueError("snapshot drift")
    return snapshots, frozen, attempts


def run_world(root: Path, world, index, mode, ask):
    journals = {}
    evidence = {}
    data = {}
    result = dict(index=index, domain=world["domain"], readings={}, protocol_failures=[])
    for org in ("handoff", "solo"):
        journal = journals[org] = Journal(root / org)
        snapshots, frozen, attempts = compose(world, org, journal, ask(org))
        evidence[org] = frozen
        result[org] = attempts
        data[org] = snapshots
        if any(a["outcome"] != "verified" for a in attempts):
            result["protocol_failures"].append(org + ":incomplete_transfer")
    # Только теперь генерируем пакет задачи и даём её независимым читателям.
    question = worlds.question(world)
    history, rules = data["handoff"][-1]
    result["snapshot"] = digest([history, rules])
    started = perf_counter_ns()
    note = memo(rules)
    result["memo_ns"] = perf_counter_ns()-started
    result["memo_bytes"] = len(note.encode())
    results = result["readings"]

    def read(name, view, changed=False):
        answer = ask(name)("read", view)
        results[name] = score(world, view, answer, changed)

    for arm in schedule(index):
        read(arm, packet(arm, question, history, rules))
    if mode != "live":
        read("one", packet("C", question, *data["handoff"][0]))
    read("alternative", packet("C", question, *data["solo"][-1]))
    primary = journals["handoff"]
    forks = evidence["forks"] = primary.forks()
    changed = worlds.question(world, True)
    read("changed", packet("C", changed, history, forks["changed"]), True)
    fresh = worlds.updated(world)
    obs, rule, attempt = episode(fresh, 0, "program", [], [], [], worlds.offline, first_ref=len(history))
    recovered = primary.recover(obs, rule, attempt)
    evidence["recovery"] = primary.recovery
    after = packet("C", worlds.question(fresh), history+obs, recovered)
    restored = worlds.offline("read", after)
    result["recovery"] = dict(measurements=obs, publication=rule, action=restored)
    expected_next = changed["inputs"][0]["source"]
    result["program"] = dict(historical=forks["historical"], neighbor_unchanged=forks["neighbor"] == rules,
                             changed_excluded=(forks["next_source"] == expected_next and
                                               all(r["source"] != expected_next for r in forks["changed"])),
                             recovered=len(recovered) == 2 and score(fresh, after, restored)["grounded"],
                             reader_stale=results["changed"]["stale_use"])
    return result, evidence
