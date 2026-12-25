"""Независимая сверка открытой паузы VI. Вход: корень artifacts/continuum3-v5."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

STATE = "f83e06720d1d09dcd87f38baf9d176a61699e75c956e23eac22a474805a363eb"
PRIOR = "61918e65515fb0605ac6290a92cbea5e776bb95f690af299357c6fe773ca2ebf"
RATES = "aa039bc4272d394468b572b96ef7da34cb0fb4718cf12cb1950a34a71a07ed07"
MODELS = {"primary": "gpt-6.3-astra", "replication": "gpt-6.2-sol"}
SERIES = "T5-vi-final-v1"
TRIAL = ("project", "world", "branch", "role", "repeat")


def check(ok, *where):
    if not ok:
        raise ValueError(" / ".join(map(str, where)))


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def verified(path, expected):
    check(sha256(path.read_bytes()).hexdigest() == expected, "sha256", path.name)


def utc(text):
    value = datetime.fromisoformat(text)
    check(value.utcoffset() == timedelta(0), "UTC", text)
    return value


def claim(index, key, name):
    check(key and key not in index, "missing or reused", name, key)
    index.add(key)


def charge(result, quote, model, rates, reference):
    check((result["model"], result["effort"], result["service_tier"], result["http"],
           result["status"], result["transport"], result["format_valid"], result["reason"]) ==
          (model, "xhigh", "default", 200, "completed", "received", True, None), "profile", reference)
    check(quote["rate_sha256"] == RATES and quote["date"] == rates["verified_utc"]
          and quote["context"] == "ordinary", "price profile", reference)
    u = result["usage"]
    cache = u["input_tokens_details"]
    writes = cache["cache_write_tokens_details"]
    w30, w12 = writes["ttl_30m_tokens"], writes["ttl_12h_tokens"]
    cached = cache["cached_tokens"]
    normal = u["input_tokens"] - cached - w30 - w12
    output = u["output_tokens"]
    reasoning = u["output_tokens_details"]["reasoning_tokens"]
    check(min(normal, w30, w12, cached, reasoning, output - reasoning) >= 0
          and w30 + w12 == cache["cache_write_tokens"]
          and u["input_tokens"] <= rates["ordinary_context_through"]
          and u["input_tokens"] + output == u["total_tokens"], "usage", reference)
    amounts = dict(input=normal, cached=cached, write_30m=w30, write_12h=w12, output=output)
    cost = sum(Decimal(rates["models"][model][k]) * v for k, v in amounts.items()) / 1000000
    check(all(Decimal(quote[k]) == cost for k in ("usd", "min_usd", "max_usd")), "quote", reference)
    return Counter(responses=1, input=u["input_tokens"], cached=cached, write_30m=w30,
                   write_12h=w12, output=output, reasoning=reasoning, usd=cost)


def summarize(groups):
    combined = sum(groups.values(), Counter())
    return {"by_model": dict(groups), "total": combined}


def scan(data):
    source = data / "continuation/VI/intermission"
    verified(source / "state.json", STATE)
    state = json.loads((source / "state.json").read_bytes())
    check(state["prior_packet"] == PRIOR and state["series"] == SERIES and state["only"] == "VI-final",
          "series")
    packet = data / "assignments/locks/outcome-packet.json"
    verified(packet, PRIOR)
    frozen = json.loads(packet.read_bytes())["published"]
    for path in ("runs/api/roster.jsonl.gz", "runs/api/calls.jsonl.gz",
                 "assignments/VI/roster.json", "assignments/VI/dispatch.json"):
        verified(data / path, frozen[path])
    for name in ("actions.jsonl", "calls.jsonl", "pending.jsonl"):
        verified(source / name, state["files"][name])
    rates = json.loads((data.parents[1] / "experiments/continuum3_v5/transport/standard-2026-12-25.json").read_bytes())
    check(digest(rates) == RATES, "rate card")
    plan = json.loads((data / "assignments/VI/dispatch.json").read_bytes())["canonical"]
    roster = json.loads((data / "assignments/VI/roster.json").read_bytes())
    check(plan["plan_sha256"] == state["plan_sha256"] and plan["series"] == SERIES
          and plan["records"] == len(roster) == 60, "frozen VI")

    assignments, dispatches, responses, receipts = set(), set(), set(), set()
    terminal = {}
    prior, added = defaultdict(Counter), defaultdict(Counter)
    with gzip.open(data / "runs/api/roster.jsonl.gz") as stream:
        for record in map(json.loads, stream):
            check(record["series"] != SERIES, "prior VI final")
            claim(assignments, record["assignment_id"], "prior assignment")
            claim(dispatches, record["dispatch_id"], "prior dispatch")
            if record["state"] == "terminal":
                terminal[record["dispatch_id"]] = (record["assignment_id"], record["requested_model"])
    with gzip.open(data / "runs/api/calls.jsonl.gz") as stream:
        for row in map(json.loads, stream):
            model = MODELS[row["role"]]
            ref = row["dispatch_id"]
            check(terminal.pop(ref) == (row["assignment_id"], model), "prior call", ref)
            claim(responses, row["response_sha256"], "response")
            claim(receipts, row["receipt_sha256"], "receipt")
            prior[model].update(charge(row, row["quote"], model, rates, ref))
    check(not terminal and len(responses) == 12826, "prior coverage")

    calls, actions, pending = (list(map(json.loads, (source / (name + ".jsonl")).read_bytes().splitlines()))
                               for name in ("calls", "actions", "pending"))
    check(len(calls) == len(actions) == state["calls"] == 180
          and len(pending) == state["pending"] == 60, "prefix length")
    starts = utc(state["approved"])
    cutoff = utc(state["at"])
    previous_finish = None
    gaps, order, record_ids = [], [], set()
    parents, patches, times = {}, {}, {}
    rounds = [Counter() for _ in range(3)]
    acts, counts = Counter(), Counter()
    for i, row in enumerate(calls + pending):
        step, position = divmod(i, 60)
        ref = row["dispatch_id"]
        role = row["role"]
        model = MODELS[role]
        identity = {k: row[k] for k in (*TRIAL, "study", "step")}
        serial = digest([SERIES, identity, model])
        label = digest([identity[k] for k in TRIAL])
        check(label in roster and row["step"] == step and row["study"] == "VI" and row["phase"] == "work"
              and row["requested_model"] == model and row["attempt"] == 1, "identity", i, ref)
        check(serial == row["assignment_id"] and ref == f"{serial}:step-{step}:try-1", "dispatch", i)
        claim(assignments, serial, "assignment")
        claim(dispatches, ref, "dispatch")
        if step == 0:
            check(label not in order and row["body_sha256"] == roster[label]["body_hash"], "initial", i)
            order.append(label)
        check(order[position] == label and parents.get(label) == row["parent"], "parent", i)
        prepared = utc(row["prepared"])
        check(times.get(label, prepared) <= prepared <= cutoff, "preparation", i)
        check(re.fullmatch("[a-f0-9]{64}", row["body_sha256"]), "body", i)
        counts[role, step] += 1
        if step == 3:
            check(row["state"] == "prepared" and all(row.get(k) is None for k in
                  ("sent", "finished", "wire_sha256", "response", "receipt", "result")), "not pending", i)
            continue

        sent, finished = utc(row["sent"]), utc(row["finished"])
        check(starts <= sent < finished <= cutoff and prepared <= sent, "timestamp", i)
        if previous_finish is not None:
            delta = sent - previous_finish
            check(delta >= timedelta(0), "overlap", i, ref)
            gaps.append(delta // timedelta(microseconds=1))
        previous_finish = times[label] = finished
        parents[label] = ref
        check(row["state"] == "terminal" and row["wire_sha256"] == row["body_sha256"]
              and row["result"]["profile_match"] is True, "delivery", i)
        claim(responses, row["response"], "response")
        claim(receipts, row["receipt"], "receipt")
        result = row["result"]
        used = charge(result, result["price"], model, rates, ref)
        added[model].update(used)
        rounds[step].update(used)
        rounds[step]["max_input"] = max(rounds[step]["max_input"], used["input"])

        action = actions[i]
        verb = action["action"]
        check((action["dispatch"], action["label"], action["step"], action["receipt_sha256"]) ==
              (ref, label, step, row["receipt"]), "action link", i)
        claim(record_ids, action["record_sha256"], "action")
        check(verb in {"read", "edit", "test"} and action["input_sha256"] == patches.get(label, digest({}))
              and (verb == "edit") == (action["patch_sha256"] != action["input_sha256"]), "patch chain", i)
        patches[label] = action["patch_sha256"]
        acts[verb] += 1

    check(set(order) == set(roster) and previous_finish == utc(state["latest"]), "end")
    check(all(counts[role, i] == 30 for role in MODELS for i in range(4)), "round coverage")
    for role, model in MODELS.items():
        check(added[model]["usd"] == Decimal(state["by_model_usd"][model]), "model amount", model)
        check(state["gates"][role] == "owner_hold" and state["roles"][role] ==
              dict(in_flight=0, pending=30, sent=90, terminal=90, total=120), "role state", role)
    check(sum(v["usd"] for v in added.values()) == Decimal(state["supplemental_cost_usd"]), "additional USD")
    check(state["rounds"] == 3 and state["workers"] == 1 and state["active"] == 0
          and state["first_submissions"] == acts["submit"] == 0 and not state["grade_started"], "hold")
    return dict(state_sha256=STATE, prior_packet_sha256=PRIOR, series=SERIES, prior=summarize(prior),
                additional=summarize(added), cumulative=summarize({m: prior[m] + added[m] for m in added}),
                rounds=rounds, actions=acts, chains=len(parents), labels_with_edits=sum(h != digest({}) for h in patches.values()),
                order_sha256=digest([r["dispatch_id"] for r in calls]), sent_first=calls[0]["sent"],
                finished_last=calls[-1]["finished"], gaps=len(gaps), minimum_gap_us=min(gaps),
                max_in_flight=1, duplicate_dispatches=0, duplicate_responses=0, duplicate_receipts=0,
                pending=len(pending), active=0, submissions=acts["submit"], grade_started=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_dir", type=Path)
    print(json.dumps(scan(parser.parse_args().data_dir.resolve()), sort_keys=True, indent=2, default=str))
