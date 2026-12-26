"""Открытые разбиения: назначение, запечатывание и автономное исполнение."""

import json
from collections import defaultdict
from dataclasses import asdict
from time import perf_counter_ns

from ..worlds import generate
from .meter import enumerate_probes, require, run_local
from .policy import KINDS, RULES, Lease, digest, encode, prepare
from .protocol import PROFILES, assignment, queue_row, record, replay, seal, simulate


N_PROJECTS = 8
MOCKS = tuple("mock-" + role for role in PROFILES)
BLIND = tuple("masked-" + rule for rule in RULES)


def panel(split):
    cases = [case for i in range(N_PROJECTS) for case in generate("VI", split, i)]
    groups = defaultdict(list)
    for case in cases:
        groups[(case["project"], case["cell"])].append(case)
    require(len(groups) == N_PROJECTS * len(KINDS) and all(
        len(pair) == 2 and pair[0]["pair"] == pair[1]["pair"] for pair in groups.values()),
        "unbalanced mirror groups")
    return cases


def mask(case):
    return dict(case, visible=dict(case["visible"], signal=None))


def packet_for(case):
    visible = case["visible"]
    return prepare(visible, Lease.issue(visible))


def schedule(split, cases, winner):
    arms = ("rules", *BLIND, *MOCKS) if split == "admit" else RULES
    for case in cases:
        for arm in arms:
            packet = packet_for(mask(case) if arm in BLIND else case)
            rule = arm.removeprefix("masked-") if arm in BLIND else winner or arm
            require(len(packet.ids) >= 2, "insufficient main-panel actions")
            yield dict(split=split, project=case["project"], case=case["case"], group=case["cell"],
                       pair=case["pair"], arm=arm, repeat=0, rule=rule, **packet.binding())


def queue(cases, rule):
    for case in cases:
        packet = packet_for(case)
        for role in PROFILES:
            yield queue_row(case["project"], case["case"], packet, role, rule)


def mirror_checks(cases, references):
    pairs = defaultdict(list)
    for case in cases:
        pairs[case["pair"]].append(case)
    for pair, (a, b) in pairs.items():
        left, right = packet_for(a), packet_for(b)
        masked = packet_for(mask(a))
        require(left.body != right.body and masked == packet_for(mask(b)), "mirror leakage")
        useful = [set(references[c["case"]]["useful"]) for c in (a, b)]
        require(all(useful) and not useful[0] & useful[1] and
                useful[0] | useful[1] == set(left.ids.values()), "invalid blind ceiling")
        options = masked.visible["actions"]
        require(len({len(encode(x)) for x in options}) == 1 and len({x["cost"] for x in options}) == 1,
                "length or cost side channel")
        yield dict(pair=pair, group=a["cell"], project=a["project"], cases=[a["case"], b["case"]],
                   visible=[digest(x.visible) for x in (left, right)], blind=digest(masked.visible),
                   disjoint=True, blind_ceiling=0.5)


def execute(row, case, reference, consumed):
    local = mask(case) if row["arm"] in BLIND else case
    snapshot = local["visible"]
    lease = Lease.issue(snapshot)
    mode = "sandbox" if row["arm"] in MOCKS else "off"
    started = perf_counter_ns()
    plan = seal(snapshot, lease, row["rule"], mode)
    require(all(row[k] == v for k, v in plan.packet.binding().items()), "stale input")
    details = {}
    if mode == "sandbox":
        role = row["arm"].removeprefix("mock-")
        header = assignment(row["project"], row["case"], plan.packet, role, row["rule"])
        body = simulate(plan.packet.body, role)
        raw = record(header, body)
        advice = replay(plan, row["project"], row["case"], role, raw, consumed)
        details = dict(ticket=json.loads(raw) if raw else None, advice=asdict(advice),
                       proposed_action=plan.packet.ids.get(advice.selected))
        actual = run_local(local, plan, advice)
    else:
        actual = run_local(local, plan)
    elapsed = perf_counter_ns() - started
    predicted = actual["action"] in reference["useful"]
    require(predicted == actual["result"], "counterfactual mismatch")
    event = dict(row, **actual, **details, predicted=predicted)
    return event, dict(assignment=digest(row), elapsed_ns=elapsed)


def run_split(out, split, winner, consumed):
    cases = panel(split)
    rows = list(schedule(split, cases, winner))
    with (out / "assignments.jsonl").open("ab") as stream:
        stream.writelines(encode(row) + b"\n" for row in rows)
    if split == "admit":
        write_lines(out / "queue-input.jsonl", queue(cases, winner))
    by_id = {case["case"]: case for case in cases}
    require(len(cases) == len(by_id), "duplicate case")
    references = {k: enumerate_probes(case) for k, case in by_id.items()}
    write_lines(out / (split + "-instruments.jsonl"), references.values())
    write_lines(out / (split + "-mirrors.jsonl"), mirror_checks(cases, references))
    # Только открытые случаи. Ни эталон, ни обратная карта не попадают в queue-input.
    write_lines(out / (split + "-inputs.jsonl"),
                (dict(case=c["case"], snapshot=c["visible"], mapping=packet_for(c).ids) for c in cases))
    events = []
    with (out / "events.jsonl").open("ab") as log, (out / "timings.jsonl").open("ab") as timings:
        for row in rows:
            key = row["case"]
            event, timing = execute(row, by_id[key], references[key], consumed)
            log.write(encode(event) + b"\n")
            timings.write(encode(timing) + b"\n")
            events.append(event)
    return events


def write_lines(path, rows):
    with path.open("xb") as file:
        file.writelines(encode(row) + b"\n" for row in rows)
