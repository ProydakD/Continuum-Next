"""Автономная сверка по назначениям и записанным ответам, без simulate и новых таймеров."""

import hashlib
import json
from dataclasses import asdict, replace

from ..oracle.decisions import judge
from .controls import controls
from .meter import enumerate_probes, require
from .policy import Lease, digest, encode
from .protocol import replay, seal
from .report import latencies, report
from .series import BLIND, MOCKS, mask, mirror_checks, packet_for, panel, queue, schedule


SPLITS = ("dev", "check", "admit")
FILES = ("assignments.jsonl", "events.jsonl", "timings.jsonl", "queue-input.jsonl",
         "winner.json", "summary.json", "controls.json", "latencies-ns.json") + tuple(
    f"{s}-{suffix}.jsonl" for s in SPLITS for suffix in ("instruments", "inputs", "mirrors"))


def hashes(out):
    return {f: hashlib.sha256((out / f).read_bytes()).hexdigest() for f in FILES}


def read_lines(path):
    raw = path.read_bytes()
    rows = [json.loads(line) for line in raw.splitlines()]
    require(raw == b"".join(encode(r) + b"\n" for r in rows), "noncanonical " + path.name)
    return rows


def verify_event(case, row, event, consumed):
    """Восстановить выбор из исходной квитанции и проверить каждый фактический шаг."""
    for key in row:
        require(encode(row[key]) == encode(event[key]), "wrong event binding")
    current = mask(case) if row["arm"] in BLIND else case
    snapshot, hidden = current["visible"], current["hidden"]
    lease = Lease.issue(snapshot)
    plan = seal(snapshot, lease, row["rule"], "replay")
    selected = plan.action
    if row["arm"] in MOCKS:
        raw = encode(event["ticket"]) if event["ticket"] is not None else None
        advice = replay(plan, row["project"], row["case"], row["arm"].removeprefix("mock-"),
                        raw, consumed)
        require(asdict(advice) == event["advice"] and advice.reason == event["reason"]
                and event["proposed_action"] == plan.packet.ids.get(advice.selected), "bad replay")
        if advice.reason == "accepted":
            selected = advice.selected
    else:
        require(event["reason"] == "off" and "ticket" not in event, "unexpected advice")
    expected = plan.packet.ids[selected]
    log = event["log"]
    require(log and event["action"] == expected and not event["violations"], "bad first action")
    costs = {action["id"]: action["cost"] for action in snapshot["actions"]}
    facts = []
    for i, probe in enumerate(log, 1):
        require(expected is not None and not facts and probe["step"] == i and
                probe["action"] == expected == probe["measurement"]["id"] and
                probe["cost"] == costs[expected], "unexpected probe")
        verdict = judge(snapshot, hidden, probe["measurement"])
        require(not verdict["violations"] and verdict["success"] is probe["success"], "bad receipt")
        if probe["success"]:
            facts.append(probe["measurement"])
        else:
            lease = replace(lease, denied=(*lease.denied, expected))
            next_plan = seal(snapshot, lease, row["rule"])
            expected = next_plan.packet.ids.get(next_plan.action)
    require((facts or expected is None) and facts == event["facts"] and
            bool(facts) is event["completed"] and event["step"] == 1 and
            event["result"] is log[0]["success"] and event["cost"] == log[0]["cost"] and
            event["total_cost"] == sum(x["cost"] for x in log), "bad verdict or price")


def verify(out, expected_sha=None):
    manifest = (out / "hashes.json").read_bytes()
    if expected_sha:
        require(hashlib.sha256(manifest).hexdigest() == expected_sha, "wrong manifest")
    require(manifest == encode(hashes(out)) + b"\n", "artifact changed")
    records = read_lines(out / "events.jsonl")
    winner = json.loads((out / "winner.json").read_bytes())
    assignments, cases, consumed = [], {}, set()
    projects, snapshots = set(), set()
    for split in SPLITS:
        local = panel(split)
        ids = {c["project"] for c in local}
        signatures = {digest(c["visible"]) for c in local}
        require(not projects & ids and not snapshots & signatures, "open split overlap")
        projects.update(ids)
        snapshots.update(signatures)
        assignments.extend(schedule(split, local, winner["winner"] if split == "admit" else None))
        references = {c["case"]: enumerate_probes(c) for c in local}
        require(not cases.keys() & references.keys(), "case overlap")
        cases.update({c["case"]: c for c in local})
        require(list(references.values()) == read_lines(out / f"{split}-instruments.jsonl"),
                "changed instrument")
        require(list(mirror_checks(local, references)) == read_lines(out / f"{split}-mirrors.jsonl"),
                "changed mirrors")
        inputs = [dict(case=c["case"], snapshot=c["visible"], mapping=packet_for(c).ids) for c in local]
        require(inputs == read_lines(out / f"{split}-inputs.jsonl"), "changed inputs")
        if split == "admit":
            require(list(queue(local, winner["winner"])) == read_lines(out / "queue-input.jsonl"),
                    "queue diverged")
            useful = {k: v["useful"] for k, v in references.items()}
    require(assignments == read_lines(out / "assignments.jsonl"), "wrong roster")
    for row, event in zip(assignments, records, strict=True):
        try:
            verify_event(cases[row["case"]], row, event, consumed)
        except (KeyError, ValueError, TypeError) as error:
            raise ValueError(f"{row['case']}/{row['arm']}: {error}") from error
    summary = report(records, useful)
    require(summary["check"] == winner, "unfrozen rule")
    times = latencies(assignments, read_lines(out / "timings.jsonl"))
    for name, result in (("summary", summary), ("latencies-ns", times),
                         ("controls", controls(winner["winner"]))):
        require((out / (name + ".json")).read_bytes() == encode(result) + b"\n", "mismatch: " + name)
    return dict(assignments=len(records), synthetic_attempts=len(consumed),
                measurements=sum(len(x["log"]) for x in records), violations=summary["violations"],
                model_calls=0, headroom=summary["admit"]["headroom"], state=summary["state"],
                manifest_sha256=hashlib.sha256(manifest).hexdigest())
