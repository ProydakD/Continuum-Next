"""Финал VI после первого среза. Этот модуль никогда не создаёт отправки."""
from collections import Counter
from decimal import Decimal

from .audit import read, require, same, sha, stream, unique, verify_files
from .vi_checkpoint import ROLES, accounting, check_prefix, check_sequence

# Три репозитория одного владельца — заранее оговорённая чувствительность.
ONE_OWNER = {"vf-06", "vf-07", "vf-08"}


def link_prefix(prior, pending, completed, resumed):
    """Продолжение не должно переписать или повторно оплатить r1–r3."""
    final = unique(completed, "dispatch_id")
    for row in prior:
        require(final.get(row["dispatch_id"]) == row, "initial VI payment changed")
    for row in pending:
        actual = final.get(row["dispatch_id"])
        require(actual and actual["sent"] >= resumed and all(
            actual[k] == v for k, v in row.items() if k not in ("sent", "finished", "state", "wire_sha256")),
            "VI continuation changed a prepared request")


def check_authorizations(calls, records, resumed):
    """Сверить локальное решение до каждого следующего вызова. Сумма лимита непублична."""
    approvals = unique(records, "dispatch")
    by_role = Counter()
    end = None
    for i, row in enumerate(sorted(calls, key=lambda x: x["sent"])):
        result, role = row["result"], row["role"]
        usd = Decimal(result["price"]["usd"])
        if row["step"] >= 3:
            decision = approvals.pop(row["dispatch_id"], None)
            require(decision and decision["role"] == role and decision["body"] == row["body_sha256"]
                    and decision["prior_confirmed"] == i and resumed <= decision["at"] <= row["sent"]
                    and (not end or end <= decision["at"]), "VI authorization order")
            spent = {k: Decimal(x) for k, x in decision["by_role_spent"].items()}
            usage = result["usage"]
            require(spent == by_role and sum(spent.values()) == Decimal(decision["prior_spent"])
                    and Decimal(decision["estimated_high_usd"]) >= usd
                    and usage["input_tokens"] <= decision["input_envelope"]
                    and usage["output_tokens"] <= decision["max_provider_output"],
                    "VI authorization cost")
        by_role[role] += usd
        end = row["finished"]
    require(not approvals, "unused VI authorizations")


def check_rounds(folder, calls, state):
    commands = unique(read(folder / "commands.json"), "label")
    require(all(commands.get(x["label"]) == x for x in read(folder / "r3-commands.json")),
            "VI initial log replaced")
    rounds = read(folder / "rounds.json")
    active = {x["label"] for x in commands.values() if "--coordinator" in x["command"]}
    charged, count = Decimal(0), 0
    expected = sum(state["first"].values())
    previous = ""
    for i, step in enumerate(rounds, 1):
        phase = "live" if i == 1 else "resume"
        key = f"vi-final/r{i}-{phase}"
        require(key in active and step["round"] == i and step["worker_count"] == 1, "wrong VI round")
        active.remove(key)
        command = commands[key]
        body = command["command"]
        require(body[-3:] == ["--coordinator", "--workers", "1"] and body[-5] == phase
                and command["exit"] == 0 and command["started"] == step["dispatch_start"]
                and command["finished"] == step["dispatch_end"], "wrong VI launch")
        observed = [r for r in calls if r["step"] == i - 1]
        require(len(observed) == expected > 0 and previous <= command["started"]
                and all(command["started"] <= r["sent"] <= r["finished"] <= command["finished"]
                        for r in observed), "VI dispatch window")
        count += len(observed)
        charged += sum(Decimal(r["result"]["price"]["usd"]) for r in observed)
        expected = step["state"].get("added", 0)
        require(count == step["cumulative_calls"] == step["audit"]["records"]
                and count + expected == step["post_check"] and charged == Decimal(step["cumulative_usd"])
                and step["audit"]["same_runtime"] and step["audit"]["ok"], "VI round accounting")
        previous = command["finished"]
    require(not active and not expected and count == len(calls), "unclosed VI round")


def check_early_actions(folder):
    earlier = unique(stream(folder / "intermission/actions.jsonl"), "dispatch")
    for trial in stream(folder / "tables/trials.jsonl"):
        for i, action in enumerate(trial["actions"][:3]):
            step = earlier.pop(action["dispatch"], None)
            require(step and step["step"] == i and step["label"] == trial["label"]
                    and step["output_sha256"] == action["output"] and step["patch_sha256"] == action["patch"]
                    and step["record_sha256"] == action["record"] and step["action"] == action["action"]
                    and step["receipt_sha256"] == action["receipt"], "VI tool history changed")
    require(not earlier, "VI tool history missing")


def verify_activity(data):
    """Сверка полномочий, расписания и двух срезов. Только стандартная библиотека."""
    folder = data / "continuation/VI"
    lock = read(folder / "outcomes.json")
    inputs = data / "assignments/locks"
    require(lock["previous"] == sha(inputs / "outcome-packet.json")
            and lock["assignments"] == sha(inputs / "VI-assignments.json")
            and lock["temporal"] == sha(inputs / "VI-temporal.json"), "wrong predecessor")
    verify_files(folder, lock["files"])
    permissions = read(folder / "authority.json")
    plan = read(data / "assignments/VI/dispatch.json")["canonical"]
    previous = read(data / "runs/api/hold-audit.json")
    old_vi = previous["controls"]["vi-final"]
    final = permissions["operations"]
    require(permissions["workers"] == 1 and permissions["only"] == "VI-final"
            and permissions["previous_pause"] == previous["pause"] < permissions["approved"]
            and plan["plan_sha256"] == permissions["plan_sha256"] == old_vi["plan_sha256"]
            == final["plan_sha256"]
            and plan["series"] == permissions["series"] == lock["series"] == final["series"]
            and final["gates"] == dict.fromkeys(ROLES, "owner_hold"), "VI scope or plan mismatch")
    calls = list(stream(folder / "tables/calls.jsonl"))
    checkpoint, _ = check_prefix(data)
    link_prefix(stream(folder / "intermission/calls.jsonl"), stream(folder / "intermission/pending.jsonl"),
                calls, permissions["resumed"])
    check_early_actions(folder)
    require(checkpoint["approved"] == permissions["approved"]
            and checkpoint["at"] < permissions["resumed"]
            <= min(row["sent"] for row in calls if row["step"] >= checkpoint["rounds"]),
            "resumption scope mismatch")
    activity = check_sequence(calls, permissions["approved"])
    require(activity["first"] == {k: old_vi["roles"][k]["pending"] for k in ROLES}
            and sum(activity["first"].values()) == plan["records"] == 60
            and activity["calls"] == lock["confirmed"]
            and activity["last_sent"] == final["last_start"]
            and activity["last_finished"] == final["last_end"] <= permissions["closed"] <= lock["utc"],
            "VI roster or completion mismatch")
    for role, count in activity["counts"].items():
        totals = final["roles"][role]
        require(count == totals["sent"] == totals["terminal"] == totals["total"]
                and totals["pending"] == totals["in_flight"] == 0, "unfinished VI receipt")
    approvals = read(folder / "authorized-steps.json")
    require(len(approvals) == permissions["cap_checks"] == len(calls) - checkpoint["calls"],
            "missing VI authorizations")
    check_authorizations(calls, approvals, permissions["resumed"])
    check_rounds(folder, calls, activity)
    return dict(activity, complete=True, pending=0,
                submissions=sum(row["first"]["action"] == "submit"
                                for row in stream(folder / "tables/trials.jsonl")))


def by_owner(records):
    """Сначала среднее внутри владельца, затем равный вес каждому владельцу."""
    rows = sorted(records, key=lambda x: x["project"])
    require(len(rows) == len({x["project"] for x in rows}) == 6 and
            ONE_OWNER <= {x["project"] for x in rows}, "wrong owner roster")
    cluster = [x for x in rows if x["project"] in ONE_OWNER]
    require(all(x["n"] == 1 and x["model"] == rows[0]["model"] for x in rows), "different VI units")
    group = dict(metric="VI", model=rows[0]["model"], candidate="FULL", baseline="SQL",
                 project="vf-06+07+08", n=len(cluster))
    for side in ("a", "b"):
        passed = sum(x[side + "_sum"] for x in cluster)
        missing = Counter()
        for x in cluster:
            missing.update(x.get(side + "_missing", {}))
        group[side + "_sum"] = passed
        group[side] = passed / len(cluster)
        if missing:
            group[side + "_done"] = len(cluster) - missing.total()
            group[side + "_missing"] = dict(missing)
            group[side + "_lo"] = group[side]
            group[side + "_hi"] = (passed + missing.total()) / len(cluster)
    return [x for x in rows if x["project"] not in ONE_OWNER] + [group]


def calculate(data, role, owner=False):
    from ..stats import analyze, read_panel

    folder = data / "continuation/VI"
    tables = folder / "tables"
    config = read(data / "prereg.json")
    study = config["studies"]["VI"]
    roster = read(tables / "families.json")
    source = tables / (role + ".jsonl")
    require(roster == sorted({r["project"] for r in read(tables / "roster.json").values()})
            and len(roster) == study["n"], "wrong family roster")
    if owner:
        expected = by_owner(stream(source))
        source = folder / ("owners-" + role + ".jsonl")
        require(list(stream(source)) == expected, "owner grouping changed")
        roster = [r["project"] for r in expected]
    panel = read_panel(source, expected=4 if owner else study["n"], roster=roster,
                       descriptive=owner or role == "replication")
    require(panel.model == config["api"][role] and panel.identity["contrasts"] == study["metric"]
            and panel.source_sha256 != study["check_rows"], "VI model or comparison changed")
    if role == "primary" and not owner:
        design = read(data / "checks/power" / study["plan"])
        require(panel.n == design["planned_n"] and all(design[k] == v for k, v in panel.identity.items()),
                "VI design mismatch")
    return analyze(panel)


def verify(data):
    from ..development.analysis import replay
    from .vi_tables import breakdown

    activity = verify_activity(data)
    folder = data / "continuation/VI"
    tables = folder / "tables"
    bill = accounting(data, tables)
    charge = read(folder / "charges.json")
    add = bill["VI_final"]
    cfg = read(folder / "authority.json")
    require(charge["price_table"] == read(data / "runs/api/accounting.json")["prices"]
            and charge["calls"] == activity["calls"] == add["calls"]
            and charge["plan_sha256"] == cfg["plan_sha256"] and charge["series"] == cfg["series"],
            "VI billing scope mismatch")
    groups = unique(charge["groups"], "role")
    require(groups.keys() == set(ROLES), "unexpected VI reader")
    for role, group in groups.items():
        name = cfg["models"][role]
        require(group["returned_model"] == group["requested_model"] == name
                and add["received"][name] == group["unique_receipts"] == activity["counts"][role]
                and Decimal(add["by_model"][name]) == Decimal(group["total_usd"]), "VI receipt ledger")
    lock = read(folder / "outcomes.json")
    for name in ("roster.json", "freeze.json"):
        require(sha(tables / name) == sha(data / "assignments/VI" / name), "VI assignment drift")
    require(sha(tables / "pins.json") == lock["first_submissions"], "VI submission pin")
    replay(tables)
    require(same(breakdown(folder), read(folder / "breakdown.json")), "VI per-assignment replay")
    require(bill == read(folder / "accounting.json"), "updated VI charge mismatch")
    estimates = {}
    for role in ROLES:
        for owner in (False, True):
            label = ("owners-" if owner else "") + role
            got = calculate(data, role, owner)
            require(same(got, read(folder / (label + ".json"))), "VI estimate mismatch: " + label)
            metric = got["metrics"]["VI"]
            estimates[label] = (metric["effect"], metric["interval"], metric["decision"])
    return dict(activity=activity, usage=bill, estimates=estimates)
