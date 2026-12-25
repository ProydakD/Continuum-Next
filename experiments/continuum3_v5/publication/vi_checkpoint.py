"""Остановка после третьего инструмента VI. Платёж не означает сдачу патча."""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal

from .audit import read, require, sha, stream, unique, verify_files
from .roster import digest

# Отпечаток промежуточного среза до какого-либо решения закрытого судьи.
STOP_SHA = "f83e06720d1d09dcd87f38baf9d176a61699e75c956e23eac22a474805a363eb"
ROLES = ("primary", "replication")
DIMENSIONS = ("study", "project", "world", "branch", "role", "repeat", "step")


def check_sequence(rows, approved):
    """Фиксация sent предшествует HTTP, finished следует за получением результата."""
    require(rows, "empty VI dispatch log")
    previous = datetime.fromisoformat(approved)
    counts, initial = Counter(), Counter()
    seen, receipts = set(), set()
    for row in sorted(rows, key=lambda x: x["sent"]):
        start, end = map(datetime.fromisoformat, (row["sent"], row["finished"]))
        require(previous <= start <= end, "unapproved or overlapping VI dispatch")
        previous = end
        require(row["study"] == "VI" and row["role"] in ROLES and row["state"] == "terminal"
                and row["phase"] == "work" and row["attempt"] == 1, "unexpected VI dispatch")
        require(row["response"] and row["response"] not in seen, "missing or repeated VI receipt")
        require(row["receipt"] and row["receipt"] not in receipts, "missing or repeated VI receipt hash")
        receipts.add(row["receipt"])
        seen.add(row["response"])
        counts[row["role"]] += 1
        if row["step"] == 0:
            initial[row["role"]] += 1
    return dict(calls=len(seen), counts=dict(counts), first=dict(initial),
                last_sent=max(x["sent"] for x in rows), last_finished=max(x["finished"] for x in rows))


def validate_chains(roster, calls, pending, actions, info):
    steps = defaultdict(dict)
    for row in calls + pending:
        label = digest([row[k] for k in ("project", "world", "branch", "role", "repeat")])
        assignment = digest([info["series"], {k: row[k] for k in DIMENSIONS}, row["requested_model"]])
        require(label in roster and row["study"] == "VI" and row["phase"] == "work"
                and row["role"] in ROLES and row["attempt"] == 1
                and row["step"] not in steps[label] and row["assignment_id"] == assignment
                and row["dispatch_id"] == f"{assignment}:step-{row['step']}:try-1",
                "unassigned or repeated VI step")
        steps[label][row["step"]] = row
    require(steps.keys() == roster.keys(), "missing VI task")
    for label, sequence in steps.items():
        require(set(sequence) == {0, 1, 2, 3} and sequence[0]["body_sha256"] == roster[label]["body_hash"],
                "incomplete VI prefix")
        parent, before = None, digest({})
        for i in range(4):
            call = sequence[i]
            require(call["parent"] == parent and call["requested_model"] == sequence[0]["requested_model"],
                    "disconnected parent")
            if i:
                require(sequence[i - 1]["finished"] <= call["prepared"], "premature tool result")
            if i == 3:
                require(call["state"] == "prepared" and call["sent"] is call["finished"] is None
                        and call["wire_sha256"] is None and call["prepared"] <= info["at"],
                        "step 4 was not pending")
                continue
            parent = call["dispatch_id"]
            require(parent in actions and call["prepared"] <= call["sent"], "missing tool action")
            action = actions[parent]
            require(call["wire_sha256"] == call["body_sha256"] and action["receipt_sha256"] == call["receipt"]
                    and action["label"] == label and action["step"] == i and action["input_sha256"] == before
                    and action["action"] in ("read", "edit", "test"), "wrong tool chain")
            before = action["patch_sha256"]


def check_commands(commands, calls, state):
    """Связать три разрешённых запуска с интервалами фактических отправок."""
    catalog = unique(commands, "label")
    blocked = {label for label, item in catalog.items() if item["exit"] != 0}
    require(blocked == {"vi-final/network-r4", "continuation/vi-serial"} and
            all(catalog[key]["exit"] == 1 and catalog[key]["outcome"] == "coordinator_hold"
                for key in blocked), "missing coordinator stop")
    actual = {name for name, run in catalog.items() if "--coordinator" in run["command"]}
    require(actual == {"vi-final/r1-live", "vi-final/r2-resume", "vi-final/r3-resume"}, "VI launch scope")
    previous = state["approved"]
    for i, stage in enumerate(("live", "resume", "resume")):
        entry = catalog[f"vi-final/r{i + 1}-{stage}"]
        require(entry["command"][-6:] == ["transport", stage, "$R/.work/t5/network/vi-final/queue.sqlite",
                                          "--coordinator", "--workers", "1"], "VI dispatch command")
        group = [r for r in calls if r["step"] == i]
        require(group and previous <= entry["started"] <= min(r["sent"] for r in group)
                and max(r["finished"] for r in group) <= entry["finished"], "VI dispatch window")
        previous = entry["finished"]
    stop = catalog["vi-final/network-r4"]
    require(previous <= stop["started"] <= stop["finished"] <= state["at"], "VI stop time")


def check_prefix(data):
    folder = data / "continuation/VI/intermission"
    require(sha(folder / "state.json") == STOP_SHA, "VI checkpoint changed")
    state = read(folder / "state.json")
    verify_files(folder, state["files"])
    calls = list(stream(folder / "calls.jsonl"))
    pending = list(stream(folder / "pending.jsonl"))
    actions = unique(stream(folder / "actions.jsonl"), "dispatch")
    plan = read(data / "assignments/VI/dispatch.json")["canonical"]
    require(plan["series"] == state["series"] and plan["plan_sha256"] == state["plan_sha256"]
            and state["prior_packet"] == sha(data / "assignments/locks/outcome-packet.json")
            and state["only"] == "VI-final" and state["workers"] == 1 and state["rounds"] == 3
            and state["gates"] == dict.fromkeys(ROLES, "owner_hold")
            and read(data / "runs/api/hold-audit.json")["pause"] < state["approved"]
            and not state["grade_started"] and state["active"] == state["first_submissions"] == 0,
            "different VI checkpoint")
    require(len(calls) == len(actions) == state["calls"] == 180
            and len(pending) == state["pending"] == plan["records"] == 60, "wrong VI counts")
    check_commands(read(folder.parent / "r3-commands.json"), calls, state)
    activity = check_sequence(calls, state["approved"])
    require(activity["last_finished"] == state["latest"] < state["at"], "unexpected VI finish")
    validate_chains(read(data / "assignments/VI/roster.json"), calls, pending, actions, state)
    require(activity["first"] == dict.fromkeys(ROLES, 30) and activity["counts"] == dict.fromkeys(ROLES, 90),
            "VI prefix role totals")
    return state, activity


def verify_activity(data):
    folder = data / "continuation/VI"
    require(not (folder / "tables").exists() and not (folder / "outcomes.json").exists(), "unexpected VI outcomes")
    state, activity = check_prefix(data)
    return dict(activity, complete=False, pending=state["pending"], submissions=0)


def accounting(data, table_dir):
    """Пересчитать физические вызовы VI и дополнить, а не заменить прежний счёт."""
    from ..transport.accounting import DEFAULT_RATES, price

    prior = data / "runs/api"
    previous = read(prior / "accounting.json")
    models = read(data / "prereg.json")["api"]
    old_ids = {row["dispatch_id"] for row in stream(prior / "roster.jsonl.gz")}
    old_receipts, old_responses = set(), set()
    for row in stream(prior / "calls.jsonl.gz"):
        old_receipts.add(row["receipt_sha256"])
        old_responses.add(row["response_sha256"])
    require(previous["prices"] == digest(DEFAULT_RATES), "tariff drift")
    spend, tokens, received = Counter(), Counter(), Counter()
    for call in stream(table_dir / "calls.jsonl"):
        require(call["dispatch_id"] not in old_ids and call["response"] not in old_responses
                and call["receipt"] not in old_receipts,
                "dispatch or receipt already charged")
        model = models[call["role"]]
        result = call["result"]
        require(result["transport"] == "received" and result["http"] == 200 and result["profile_match"]
                and result["effort"] == "xhigh" and result["model"] == model == call["requested_model"],
                "unexpected VI model")
        quote = price(result, model, call["sent"][:10])
        require(quote["usd"] is not None and quote == result["price"], "VI billing mismatch")
        received[model] += 1
        spend[model] += Decimal(quote["usd"])
        usage = result["usage"]
        details = usage["input_tokens_details"]
        for name, value in (("input", usage["input_tokens"]), ("output", usage["output_tokens"]),
                            ("cached", details["cached_tokens"]), ("cache_write", details["cache_write_tokens"]),
                            ("reasoning", usage["output_tokens_details"]["reasoning_tokens"])):
            tokens[model + "/" + name] += value
    current = dict(calls=sum(received.values()), received=dict(received), tokens=dict(tokens),
                   by_model={m: str(a) for m, a in spend.items()}, usd=str(sum(spend.values())))
    cumulative = dict(calls=current["calls"] + previous["unique_receipts"],
                      received=dict(received + Counter(previous["received"])),
                      tokens=dict(tokens + Counter(previous["tokens"])),
                      by_model={m: str(a + Decimal(previous["usd"][m])) for m, a in spend.items()},
                      usd=str(sum(spend.values()) + Decimal(previous["total_usd"])))
    return dict(VI_final=current, cumulative=cumulative)


def verify(data):
    activity = verify_activity(data)
    folder = data / "continuation/VI"
    bill = accounting(data, folder / "intermission")
    state = read(folder / "intermission/state.json")
    require(bill == read(folder / "r3-cost.json") and
            bill["VI_final"]["by_model"] == state["by_model_usd"]
            and bill["VI_final"]["usd"] == state["supplemental_cost_usd"], "VI cost ledger")
    return dict(activity=activity, usage=bill)
