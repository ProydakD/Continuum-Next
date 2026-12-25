"""Поток событий. Один worker на все сессии или отдельный на каждую."""

import json
import os
import sys
from pathlib import Path

from . import judge, policy
from .common import GENERATION, PORTS, check, digest, journal
from .handoff import measure, old_prefix, projection, put, select, summary
from .patches import patch

PHASES = ("collect", "infer", "migrate", "block", "reissue", "verify", "withdraw", "repair")
KEYS = ("local", "km", "shore", "main-price", "isle-price", "release", "stop")


def withdrawal(serial, target, reason):
    return dict(op="withdraw", id=serial, target=target, reason=reason)


def permit_clear(history, candidate):
    """Решение о снятии запрета отдельно от логики журнала и от свежести публикации."""
    active = {r["event"]["id"]: r for r in history if r["withdrawn"] is None}
    gate = active.get("p1")
    if not gate or not active.get("t1"):
        return "missing_gate_or_original"
    serial = candidate["payload"]["serial"]
    first = next((r for r in history if r["event"]["payload"].get("serial") == serial), None)
    if first is None or first["rev"] <= gate["rev"]:
        return "not_measured_after_gate"
    if (first["event"] != candidate or active.get(candidate["id"]) != first
            or candidate["source"] != "audit" or not judge.valid_meter(candidate)):
        return "unverified_or_not_independent"
    original = active["t1"]["event"]
    if (not judge.valid_meter(original)
            or original["payload"]["rows"] != candidate["payload"]["rows"]):
        return "conflicting_evidence"
    return "new_independent_measurement"


def state(db):
    result = select(db, KEYS)
    return dict(selection=result, eligible=(result[5]["action"] == "use"
                                           and result[6]["reason"] in ("missing", "withdrawn")))


def facts(db):
    return {r["event"]["id"]: r["event"] for r in
            db.query(dict(op="facts", scope="shipping", conditions="prod", version="v2"))["rows"]}


class Session:
    def __init__(self, db):
        self.db = db
        self.writes = []

    def apply(self, event):
        receipt = self.db.apply(event)
        self.writes.append(dict(event=event, receipt=receipt))

    def collect(self):
        for event in old_prefix():
            self.apply(event)
        return dict(first="scale", reason="need boundary before combining",
                    visible=["b1", "b9", "n1"], changed="band_only",
                    selection=select(self.db, ["band", "distance", "rule"], "v1"))

    def infer(self):
        self.apply(measure("k1"))
        events = [r["event"] for r in self.db.query(dict(op="facts"))["rows"]]
        answer, excluded = policy.combine(events)
        check(judge.valid_conclusion(answer, events), "unsupported old conclusion")
        self.apply(summary(answer))
        self.apply(withdrawal("w0", "n1", "conflicts with direct measurement"))
        return dict(first="odometer", reason="missing independent rounding test",
                    visible=[e["id"] for e in events], rejected=excluded, changed=answer,
                    selection=select(self.db, ["rule", "distance-note"], "v1"))

    def migrate(self):
        old = projection(self.db)
        signal = dict(generation=GENERATION, ring=list(PORTS))
        current = select(self.db, ["rule"])
        first = policy.first_probe(old, **signal)
        probes = []
        for port in [first["port"], *(p for p in PORTS if p != first["port"])]:
            local = measure("t1", port)
            probes.append(dict(port=port, reply=local["id"] if local else None))
            if local:
                break
        check(local is not None, "no local proof")
        distance, coast = measure("q1", port), measure("i1", port)
        for event in (local, distance, coast):
            self.apply(event)
        rule = policy.local_rule(local, coast, distance)
        self.apply(put("m1", "main-price", "rule", {"max": rule["mainMax"]},
                       requires=["local", "km"]))
        self.apply(put("j1", "isle-price", "rule", {"max": rule["isleMax"]},
                       requires=["shore", "km"]))
        self.apply(put("d1", "release", "rule", rule, requires=["main-price", "isle-price"]))
        return dict(visible=dict(history=old, signal=signal, v2_selection=current), first=first,
                    reason=first["reason"], probes=probes, changed=rule,
                    recovery="empty_reply" if len(probes) > 1 else None,
                    extra_checks=["q1", "i1"], **state(self.db))

    def block(self):
        self.apply(put("p1", "stop", "release-control", {"needs": "independent_recheck"}))
        return dict(first="check_gate", visible=["t1", "p1"], reason="new release hold",
                    changed="blocked", **state(self.db))

    def reissue(self):
        original = facts(self.db)["t1"]
        self.apply(original)
        copy = dict(original, id="e1", key="reissued")
        self.apply(copy)
        reason = permit_clear(self.db.query(dict(op="history"))["rows"], copy)
        check(reason != "new_independent_measurement", "old receipt accepted")
        return dict(first="repeat_t1", reason=reason, visible=["p1", "t1", "e1"],
                    changed="still_blocked", **state(self.db))

    def verify(self):
        port = facts(self.db)["t1"]["payload"]["port"]
        audit = measure("u1", port)
        self.apply(audit)
        reason = permit_clear(self.db.query(dict(op="history"))["rows"], audit)
        check(reason == "new_independent_measurement", "audit not accepted")
        self.apply(withdrawal("w1", "p1", "verified against u1 after hold"))
        return dict(first="audit", visible=["t1", "p1", "u1"], reason=reason,
                    changed="released", **state(self.db))

    def withdraw(self):
        impact = self.db.query(dict(op="impact", scope="shipping", key="local"))
        self.apply(withdrawal("w2", "t1", "retired local snapshot"))
        return dict(first="impact_local", visible=["t1", "u1", "i1", "q1"],
                    reason="retire only t1, audit is not direct support", changed=impact,
                    **state(self.db))

    def repair(self):
        port = facts(self.db)["u1"]["payload"]["port"]
        self.apply(measure("t2", port))
        active = facts(self.db)
        current = state(self.db)
        check(current["eligible"], "release still prohibited")
        rule = policy.local_rule(active["t2"], active["i1"], active["q1"])
        proposal = dict(action="apply", rule=rule, basis=["t2"])
        result = patch(Path("modified"), proposal, active["t2"])
        check(result["admitted"], "JS acceptance failed")
        return dict(first="renew", visible=["u1", "t2", "i1", "q1"],
                    reason="replace retired root with new measurement", changed=proposal,
                    patch=result, **current)


def snapshot(db):
    log = db.query(dict(op="changes", limit=100))
    check(log["next"] is None, "unexpected second page")
    return dict(rev=log["rev"], sha256=digest(log["events"]))


def execute(branch, phases):
    out, metrics = [], []
    db, previous = None, None
    try:
        for phase in phases:
            reset = branch == "EMPTY" and PHASES.index(phase) >= 2
            name = "current.db" if reset else "history.db"
            if previous != name:
                if db:
                    db.close()
                db = journal(branch, Path(name))
                previous = name
            before = snapshot(db)
            session = Session(db)
            action = getattr(session, phase)()
            after = snapshot(db)
            audit = db.query(dict(op="audit"))
            check(audit == {"ok": True, "rev": after["rev"]}, "audit failed")
            out.append(dict(step=phase, version="v2" if PHASES.index(phase) >= 2 else "v1",
                            before=before, writes=session.writes, decision=action, after=after))
    finally:
        if db:
            db.close()
            if branch == "FULL":
                metrics.append(db.metrics())
    return dict(pid=os.getpid(), parent=os.getppid(), steps=out, metrics=metrics)


if __name__ == "__main__":
    print(json.dumps(execute(sys.argv[1], sys.argv[2:])))
