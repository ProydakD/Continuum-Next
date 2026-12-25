"""Независимый локальный пересчёт закрытой серии VI по открытым проекциям."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import gzip
from hashlib import sha256
from itertools import product
import json
from math import fsum, isclose, prod
from pathlib import Path
from statistics import fmean, median

ROOT = "ae1eb9762e5469f44d59d3ca46da31e7bed0dfd54a87a030e0136add36c4771f"
RATES = "aa039bc4272d394468b572b96ef7da34cb0fb4718cf12cb1950a34a71a07ed07"
MODELS = {"primary": "gpt-6.3-astra", "replication": "gpt-6.2-sol"}
SERIES = "T5-vi-final-v1"
BRANCHES = ("EMPTY", "FULL", "LOCAL", "NOTE", "SQL")
TRIAL = ("project", "world", "branch", "role", "repeat")
FAMILIES = tuple(f"vf-{i:02}" for i in range(3, 9))


def check(ok, *site):
    if not ok:
        raise ValueError(" / ".join(map(str, site)))


def same(a, b, *site):
    if isinstance(a, float) and isinstance(b, (float, int)):
        matches = isclose(a, b, abs_tol=1e-8, rel_tol=0)
    else:
        matches = a == b
    check(matches, *site, f"{str(a)[:96]} != {str(b)[:96]}")


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with (gzip.open if path.suffix == ".gz" else open)(path, "rb") as stream:
        yield from map(json.loads, stream)


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def verify(path, expected):
    same(sha256(path.read_bytes()).hexdigest(), expected, "sha256", path.name)


def timestamp(value):
    t = datetime.fromisoformat(value)
    same(t.utcoffset(), timedelta(0), value)
    return t


def index(values, field):
    result = {}
    for value in values:
        key = value[field]
        check(key and key not in result, "duplicate", field, key)
        result[key] = value
    return result


def frozen_inputs(data, vi):
    verify(vi / "outcomes.json", ROOT)
    seal = read(vi / "outcomes.json")
    same((seal["study"], seal["series"], len(seal["files"])), ("VI", SERIES, 22), "scope")
    for path, expected in seal["files"].items():
        verify(vi / path, expected)
    for name, expected in read(vi / "tables/manifest.json").items():
        same(seal["files"]["tables/" + name], expected, "manifest", name)
    locks = data / "assignments/locks"
    for name, field in [("VI-assignments", "assignments"), ("VI-temporal", "temporal"),
                        ("outcome-packet", "previous")]:
        verify(locks / (name + ".json"), seal[field])
    old = read(locks / "outcome-packet.json")
    for name in ("runs/api/roster.jsonl.gz", "runs/api/calls.jsonl.gz", "assignments/VI/dispatch.json"):
        verify(data / name, old["published"][name])
    original = read(locks / "VI-assignments.json")
    same((original["prereg"], original["temporal"], original["sent_at_lock"], original["assignments"]),
         (old["prereg"], seal["temporal"], 0, 60), "frozen assignment")
    for name in ("freeze.json", "roster.json"):
        verify(vi / "tables" / name, original["files"][name])
        same(original["files"][name], old["published"]["assignments/VI/" + name], name)
    temporal = read(locks / "VI-temporal.json")
    task_for = {v["family"]: v["case"] for v in temporal["items"] if v["split"] == "final"}
    freeze = read(vi / "tables/freeze.json")
    roster = read(vi / "tables/roster.json")
    same(digest(roster), freeze["roster_sha256"], "roster")
    same(read(vi / "tables/families.json"), list(FAMILIES), "families")
    expected = set(product(FAMILIES, BRANCHES, MODELS))
    tasks = {}
    for label, item in roster.items():
        key = item["project"], item["branch"], item["role"]
        check(key in expected, "extra cell", key)
        expected.remove(key)
        same(item["world"], task_for[key[0]], label)
        same(item["task_digest"], tasks.setdefault(key[0], item["task_digest"]), key)
        same((item["study"], item["phase"], item["repeat"], item["step"]), ("VI", "work", 0, 0), label)
        same(label, digest([item[k] for k in TRIAL]), "trial", key)
    check(not expected and len(set(tasks.values())) == 6, "incomplete roster")
    plan = read(data / "assignments/VI/dispatch.json")["canonical"]
    same((freeze["plan_sha256"], freeze["series"]), (plan["plan_sha256"], SERIES), "plan")
    rate = read(data.parents[1] / "experiments/continuum3_v5/transport/standard-2026-12-25.json")
    same(digest(rate), RATES, "rate card")
    return seal, roster, rate, plan["plan_sha256"]


def usage(result, quote, model, rates, reference):
    same((result["model"], result["effort"], result["service_tier"], result["format_valid"],
          result["http"], result["transport"], result["status"], result["reason"]),
         (model, "xhigh", "default", True, 200, "received", "completed", None), reference, "response")
    same((quote["rate_sha256"], quote["date"], quote["context"]),
         (RATES, rates["verified_utc"], "ordinary"), reference, "tariff")
    u = result["usage"]
    cache = u["input_tokens_details"]
    writes = cache["cache_write_tokens_details"]
    short, long = writes["ttl_30m_tokens"], writes["ttl_12h_tokens"]
    cached = cache["cached_tokens"]
    normal = u["input_tokens"] - short - long - cached
    out = u["output_tokens"]
    reasoning = u["output_tokens_details"]["reasoning_tokens"]
    check(min(short, long, cached, normal, out - reasoning, reasoning) >= 0
          and short + long == cache["cache_write_tokens"] and u["input_tokens"] + out == u["total_tokens"]
          and u["input_tokens"] <= rates["ordinary_context_through"], reference, "usage")
    tariff = rates["models"][model]
    parts = dict(input=normal, cached=cached, write_30m=short, write_12h=long, output=out)
    amount = sum(Decimal(tariff[k]) * count for k, count in parts.items()) / 1000000
    for field in ("usd", "min_usd", "max_usd"):
        same(amount, Decimal(quote[field]), reference, field)
    return Counter(calls=1, input=u["input_tokens"], cached=cached, cache_write=short + long,
                   output=out, reasoning=reasoning, usd=amount)


def totals(group):
    result = Counter()
    for part in group.values():
        result.update(part)
    return dict(by_model=dict(group), total=result)


def combined(a, b):
    return {m: a[m] + b[m] for m in MODELS.values()}


def ledger(data, vi, rates, seal, plan):
    old_rows = index(rows(data / "runs/api/roster.jsonl.gz"), "dispatch_id")
    old_paid = index(rows(data / "runs/api/calls.jsonl.gz"), "dispatch_id")
    same(set(old_paid), {k for k, v in old_rows.items() if v["state"] == "terminal"}, "prior coverage")
    same(len(old_paid), 12826, "prior size")
    all_ids = set(index(old_rows.values(), "assignment_id"))
    all_responses = set(index(old_paid.values(), "response_sha256"))
    all_receipts = set(index(old_paid.values(), "receipt_sha256"))
    prior = defaultdict(Counter)
    for key, paid in old_paid.items():
        model = MODELS[paid["role"]]
        check(old_rows[key]["series"] != SERIES, "prior series")
        same((paid["assignment_id"], model), (old_rows[key]["assignment_id"], old_rows[key]["requested_model"]), key)
        prior[model].update(usage(paid, paid["quote"], model, rates, key))

    paid = list(rows(vi / "tables/calls.jsonl"))
    prefix = list(rows(vi / "intermission/calls.jsonl"))
    pending = list(rows(vi / "intermission/pending.jsonl"))
    same((len(prefix), len(pending), len(paid)), (180, 60, seal["confirmed"]), "prefix")
    for i, record in enumerate(prefix):
        same(paid[i], record, "prefix record", i)
    for i, record in enumerate(pending, len(prefix)):
        for field in record.keys() - {"state", "sent", "finished", "wire_sha256"}:
            same(record[field], paid[i][field], "pending", i, field)
        check(record["state"] == "prepared" and record["sent"] is None, "pending state", i)
    auth = read(vi / "authority.json")
    gates = read(vi / "authorized-steps.json")
    same((auth["workers"], auth["series"], auth["only"], auth["models"], auth["plan_sha256"],
          auth["previous_outcome"]), (1, SERIES, "VI-final", MODELS, plan, seal["previous"]), "authority")
    same(auth["cap_checks"], len(gates), "authorization count")
    same(len(gates), len(paid) - len(prefix), "post-pause authorization coverage")
    stages = read(vi / "rounds.json")
    vi_cost, initial, resumed, by_trial = (defaultdict(Counter) for _ in range(4))
    by_step, gaps = Counter(), []
    calls = index(paid, "dispatch_id")
    last = None
    for i, record in enumerate(paid):
        did = record["dispatch_id"]
        role, step = record["role"], record["step"]
        by_step[step] += 1
        model = MODELS[role]
        identity = {k: record[k] for k in (*TRIAL, "study", "step")}
        aid = digest([SERIES, identity, model])
        same((record["assignment_id"], did), (aid, f"{aid}:step-{step}:try-1"), "assignment", i)
        same((record["study"], record["phase"], record["attempt"], record["state"], record["requested_model"],
              record["wire_sha256"], record["result"]["profile_match"]),
             ("VI", "work", 1, "terminal", model, record["body_sha256"], True), i, "delivery")
        check(did not in old_rows and aid not in all_ids and record["receipt"] not in all_receipts
              and record["response"] not in all_responses, "duplicate or prior receipt", i)
        all_ids.add(aid)
        all_receipts.add(record["receipt"])
        all_responses.add(record["response"])
        start, end = timestamp(record["sent"]), timestamp(record["finished"])
        check(timestamp(record["prepared"]) <= start < end <= timestamp(auth["closed"]), "time", i)
        check(timestamp(auth["approved"]) <= start, "not approved", i)
        stage = stages[step]
        check(timestamp(stage["dispatch_start"]) <= start < end <= timestamp(stage["dispatch_end"]), "round", i)
        if last is not None:
            gaps.append((start - last) // timedelta(microseconds=1))
            check(gaps[-1] >= 0, "overlap", i)
        result = record["result"]
        used = usage(result, result["price"], model, rates, did)
        if i >= len(prefix):
            gate = gates[i - len(prefix)]
            check(max(last, timestamp(auth["resumed"])) <= timestamp(gate["at"]) <= start, "gate timing", i)
            same((gate["dispatch"], gate["body"], gate["role"], gate["prior_confirmed"]),
                 (did, record["body_sha256"], role, i), "gate", i)
            same(Decimal(gate["prior_spent"]), totals(vi_cost)["total"]["usd"], "running cost", i)
            for k, m in MODELS.items():
                same(Decimal(gate["by_role_spent"][k]), vi_cost[m]["usd"], "running model", i)
            limit = gate["input_envelope"]
            maximum = gate["max_provider_output"]
            price = rates["models"][model]
            bound = (limit * Decimal(price["write_30m"]) + maximum * Decimal(price["output"])) / 1000000
            same(bound, Decimal(gate["estimated_high_usd"]), "envelope", i)
            check(limit >= used["input"] and maximum >= used["output"] and bound >= used["usd"], "bound", i)
        last = end
        vi_cost[model].update(used)
        (initial if i < len(prefix) else resumed)[model].update(used)
        label = digest([record[k] for k in TRIAL])
        by_trial[label].update(used)
        if i == len(paid) - 1 or paid[i + 1]["step"] != step:
            audit = stage["audit"]
            same((stage["round"], stage["worker_count"], stage["cumulative_calls"], audit["records"]),
                 (step + 1, 1, i + 1, i + 1), "stage", step)
            same(Decimal(stage["cumulative_usd"]), totals(vi_cost)["total"]["usd"], "stage cost", step)
            same(audit["groups"], {"VI/" + k: vi_cost[m]["calls"] for k, m in MODELS.items()}, "stage groups", step)
            same(audit["plan_sha256"], plan, step)
    same(len(by_step), len(stages), "round count")
    for step, stage in enumerate(stages):
        addition = by_step[step + 1]
        same(stage["state"].get("added", 0), addition, "next step", step)
        same(stage["post_check"], stage["cumulative_calls"] + addition, "queue", step)
    charges = read(vi / "charges.json")
    same((charges["calls"], charges["plan_sha256"], charges["price_table"]), (len(paid), plan, RATES), "charges")
    groups = index(charges["groups"], "role")
    for role, model in MODELS.items():
        count = vi_cost[model]["calls"]
        for field in ("attempts", "terminal", "received", "unique_receipts", "assignments"):
            same(groups[role][field], count, model, field)
        same(Decimal(groups[role]["total_usd"]), vi_cost[model]["usd"], model)
        same(auth["operations"]["roles"][role], dict(total=count, sent=count, terminal=count, in_flight=0, pending=0),
             "authority state", model)
    historical = read(vi / "r3-cost.json")
    for name, costs in (("VI_final", initial), ("cumulative", combined(prior, initial))):
        for model, charges in costs.items():
            same(Decimal(historical[name]["by_model"][model]), charges["usd"], name, model)
            same(historical[name]["received"][model], charges["calls"], name, model)
            for field in ("input", "output", "cached", "cache_write", "reasoning"):
                same(historical[name]["tokens"][model + "/" + field], charges[field], name, model, field)
    summary = dict(prior=totals(prior), prefix=totals(initial), resumed=totals(resumed), final=totals(vi_cost),
                   cumulative=totals(combined(prior, vi_cost)), total_unique_responses=len(all_responses),
                   calls_per_round=[by_step[k] for k in sorted(by_step)], min_gap_us=min(gaps),
                   gaps=len(gaps), authorizations=len(gates), duplicates=0, overlaps=0)
    return summary, calls, by_trial


def evidence_interval(diffs, tail):
    """Инверсия смеси ограниченных парных e-значений, общий вес первого члена 1/2."""
    def lower(observed):
        left, right = -1., 1.
        for _ in range(48):
            t = (left + right) / 2
            z = [(x - t) / (1 + t) for x in observed]

            def component(stake):
                return prod(1 + stake * delta for delta in z)

            evidence = component(.999) / 2 + fsum(component(2. ** -j) for j in range(1, 17)) / 32
            if evidence >= 1 / tail:
                left = t
            else:
                right = t
        return left

    return dict(n=len(diffs), weight=1 / len(diffs), tail=tail, differences=diffs, effect=fmean(diffs),
                interval=[lower(diffs), -lower([-d for d in diffs])])


def score_trials(vi, roster, calls, costs):
    trials = index(rows(vi / "tables/trials.jsonl"), "label")
    pins = read(vi / "tables/pins.json")
    marks = read(vi / "first-submissions.json")
    same(set(trials), set(roster), "trial coverage")
    same(set(pins), set(roster), "pins")
    same(set(marks["rows"]), set(roster), "first timestamps")
    same(marks["pin_file"], read(vi / "outcomes.json")["first_submissions"], "pins file")
    first_last = max(v["first_ns"] for v in marks["rows"].values())
    grade_first = min(v["grade_ns"] for v in marks["rows"].values())
    grade_last = max(v["grade_ns"] for v in marks["rows"].values())
    check(first_last <= marks["grade_started"] <= marks["all_pinned"] <= grade_first
          and grade_last <= marks["outcome_file"] <= marks["grade_finished"], "local chronology")
    counts = defaultdict(Counter)
    activity = defaultdict(list)
    linked, proofs = set(), set()
    outcomes, verbs = {}, Counter()
    early = index(rows(vi / "intermission/actions.jsonl"), "dispatch")
    for label, assignment in roster.items():
        trial = trials[label]
        arm = assignment["role"], assignment["branch"]
        branch = counts[arm]
        branch.update(costs[label])
        preceding = None
        patch = digest({})
        elapsed_us = 0
        check(not trial["control"] and trial["actions"], label)
        for step, action in enumerate(trial["actions"]):
            did = action["dispatch"]
            check(did in calls and did not in linked, "action dispatch", did)
            linked.add(did)
            call = calls[did]
            same(tuple(call[k] for k in TRIAL), tuple(assignment[k] for k in TRIAL), label, step, "identity")
            same((call["step"], call["parent"], call["receipt"]), (step, preceding, action["receipt"]), did)
            if step == 0:
                same(call["body_sha256"], assignment["body_hash"], "initial body", label)
                same((action["action"], action["output"]), (trial["probe"]["action"], trial["probe"]["output_sha256"]),
                     "first probe", label)
                started = timestamp(call["sent"])
            else:
                check(timestamp(call["prepared"]) >= finished, "before previous response", did)
            finished = timestamp(call["finished"])
            elapsed_us += (finished - timestamp(call["sent"])) // timedelta(microseconds=1)
            verb = action["action"]
            verbs[verb] += 1
            check(verb in {"read", "edit", "test", "submit"}, did, verb)
            same(verb == "submit", step == len(trial["actions"]) - 1, "premature or absent submission", did)
            same(verb == "edit", action["patch"] != patch, "patch transition", did)
            if step < 3:
                projection = dict(label=label, step=step, dispatch=did, action=verb, input_sha256=patch,
                                  output_sha256=action["output"], patch_sha256=action["patch"],
                                  receipt_sha256=action["receipt"], record_sha256=action["record"])
                same(projection, early.pop(did), "prefix action", did)
            patch, preceding = action["patch"], did

        submission = dict(action="submit", label=label, dispatch=preceding, step=len(trial["actions"]) - 1,
                          patch_sha256=patch, record_sha256=trial["actions"][-1]["record"])
        same(submission, trial["first"], label, "first")
        same(digest(submission), pins[label], label, "pin")
        same(pins[label], marks["rows"][label]["first"], label, "clock pin")
        check(patch != digest({}) and trial["proof"] and trial["proof"] not in proofs, label, "proof")
        proofs.add(trial["proof"])
        success = int(trial["visible"] is True and trial["hidden"] is True and trial["reason"] == "ok")
        same(bool(success), trial["accepted"], label, "outcome")
        outcomes[arm + (assignment["project"],)] = success
        api_ms = elapsed_us / 1000
        wall_ms = ((finished - started) // timedelta(microseconds=1)) / 1000
        branch.update(n=1, passed=success, submitted=1, completed=1, useful=int(trial["probe"]["useful"]),
                      api_ms=api_ms, wall_ms=wall_ms, history_bytes=trial["history_bytes"],
                      records=trial["records"], memory_ns=trial["preparation_ns"], setup_ns=trial["update_ns"],
                      grade_ns=trial["grading_ns"], tool_ns=trial["tool_ns"])
        if success:
            active_ns = trial["preparation_ns"] + trial["grading_ns"] + trial["tool_ns"]
            activity[arm].append(active_ns / 1000000 + api_ms)
    same(linked, set(calls), "unlinked call")
    check(not early, "unlinked prefix action")
    report = read(vi / "tables/summary.json")
    for (role, arm), actual in counts.items():
        ref = report[role]["arms"][arm]
        for field in ("n", "passed", "calls", "submitted", "completed", "useful", "denied", "refused", "charge_unknown"):
            same(actual[field], ref[field], role, arm, field)
        same(actual["usd"], Decimal(ref["known_usd"]), role, arm, "cost")
        for field in ("input", "output"):
            same(actual[field], ref["tokens"][field + "_tokens"], role, arm, field)
        for field, expected in ref["totals"].items():
            same(actual[field], expected, role, arm, field)
        same(median(activity[role, arm]), ref["median_active_ms_to_pass"], role, arm, "active ms")
        for field, denominator in (("per_task_usd", "n"), ("per_success_usd", "passed")):
            same(actual["usd"] / actual[denominator], Decimal(ref[field]), role, arm, field)

    estimates = {}
    for role, model in MODELS.items():
        panel = index(rows(vi / "tables" / (role + ".jsonl")), "project")
        same(set(panel), set(FAMILIES), role, "families")
        for x, y in product(BRANCHES, repeat=2):
            pair = Counter(f"{outcomes[role, x, p]}{outcomes[role, y, p]}" for p in FAMILIES)
            same(dict(pair), {k: v for k, v in report[role]["paired"][x + "-" + y].items() if v},
                 role, x, y, "paired")
        deltas = []
        for p in FAMILIES:
            a, b = outcomes[role, "FULL", p], outcomes[role, "SQL", p]
            local = dict(metric="VI", model=model, candidate="FULL", baseline="SQL", project=p,
                         a=float(a), b=float(b), a_sum=a, b_sum=b, n=1)
            same(local, panel[p], role, p, "pair")
            deltas.append(a - b)
        owners = deltas[:3] + [fmean(deltas[3:])]
        same(fmean(deltas), report[role]["effect"], role, "effect")
        estimates[model] = dict(families=evidence_interval(deltas, .0025 if role == "primary" else .025),
                                owners=evidence_interval(owners, .025),
                                arms={b: dict(counts[role, b]) for b in BRANCHES})
    return dict(first_submissions=verbs["submit"], distinct_proofs=len(proofs), actions=verbs,
                first_to_grading_start_ns=marks["grade_started"] - first_last,
                start_to_pin_ns=marks["all_pinned"] - marks["grade_started"],
                pin_to_first_grade_ns=grade_first - marks["all_pinned"], estimates=estimates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_dir", type=Path)
    data = parser.parse_args().data_dir.resolve()
    vi = data / "continuation/VI"
    seal, roster, rates, plan = frozen_inputs(data, vi)
    amounts, calls, trial_costs = ledger(data, vi, rates, seal, plan)
    result = score_trials(vi, roster, calls, trial_costs)
    result.update(outcomes_sha256=ROOT, files_verified=len(seal["files"]), financial=amounts, first_difference=None)
    print(json.dumps(result, indent=2, sort_keys=True, default=str, allow_nan=False))


if __name__ == "__main__":
    main()
