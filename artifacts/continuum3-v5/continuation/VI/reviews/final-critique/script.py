"""Обезличенный срез VI: сверка допуска и попарные диагностические контрасты."""
import json
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from itertools import combinations, product, zip_longest
from pathlib import Path


SEAL = "ae1eb9762e5469f44d59d3ca46da31e7bed0dfd54a87a030e0136add36c4771f"
ARMS = ("FULL", "SQL", "EMPTY", "LOCAL", "NOTE")
MODELS = {"primary": "gpt-6.3-astra", "replication": "gpt-6.2-sol"}
PEERS = ("vf-06", "vf-07", "vf-08")
EARLIER = {
    "independent/calibration.json": "011bc9cce3859e78bc58a6b3025e9fa96935c78a4ea839e18caa160079d78c2e",
    "corpus/receipts.json": "5bce61a1dda5a38d26ad6e89ea306f7ac36c1e6812ebffb9f99b71b127603372",
    "corpus/selection.json": "f9e968d42662cc2abb5094827eef6f2906523c349f9e719398b552a46fa94368",
    "refusal/trials.jsonl": "35139b058a738975f305663a94544fc5f4b74c0bfa160ff18609108ae5d91780",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verified(path, expected):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, "changed input: " + path.name)
    if path.suffix == ".jsonl":
        return list(map(json.loads, raw.splitlines()))
    return json.loads(raw)


def digest(value):
    wire = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(wire.encode()).hexdigest()


def index(rows, name):
    result = {r[name]: r for r in rows}
    require(len(rows) == len(result), "duplicate " + name)
    return result


def inputs(root):
    folder = root / "continuation/VI"
    locked = verified(folder / "outcomes.json", SEAL)
    hashes = locked["files"]
    require(len(hashes) == 22, "incomplete packet")
    data = {n: verified(folder / n, h) for n, h in hashes.items()}
    for n, h in data["tables/manifest.json"].items():
        require(hashes["tables/" + n] == h, "table manifest")
    lock_dir = root / "assignments/locks"
    original = verified(lock_dir / "VI-assignments.json", locked["assignments"])
    require(original["sent_at_lock"] == 0 and original["assignments"] == 60, "assignment lock")
    for n in ("roster.json", "freeze.json"):
        require(hashes["tables/" + n] == original["files"][n], "initial inputs")
    require(original["temporal"] == locked["temporal"], "temporal lock")
    temporal = verified(lock_dir / "VI-temporal.json", locked["temporal"])
    prior = {n: verified(root / "checks/VI" / n, h) for n, h in EARLIER.items()}
    return data, prior, temporal, locked


def calibration(prior, temporal, families):
    corpus = prior["corpus/receipts.json"]
    require(corpus["correlated_owner_sensitivity"] == [list(PEERS)], "owner groups")
    declared = index(temporal["items"], "case")
    tasks = index(corpus["tasks"], "case")
    controls = prior["independent/calibration.json"]
    cases = {}
    for c in controls["cases"]:
        if c["split"] != "final":
            continue
        key = c["case"]
        prefix, task = declared[key], tasks[key]
        require(prefix["family"] == c["family"] and prefix["split"] == "final"
                and prefix["task_sha256"] == c["task_sha256"]
                and prefix["provenance"] == task["provenance_sha256"]
                and task["events"] == prefix["prefix_len"] == 4, "task chronology")
        tests = index(c["calibration"], "role")
        require(set(tests) == {"base", "ref", "negative"}, "control coverage")
        cases[c["family"]] = dict(
            case=key, archival_copy=prefix["archived_initial_issue"], chronology=prefix["chronology"],
            visible=c["visible_n"], hidden=c["hidden_n"], runner_pending=c["runner_pending"],
            hidden_passed={k: x["hidden_passed"] for k, x in tests.items()},
            visible_passed={k: x["visible"] for k, x in tests.items()},
            passed={k: x["ok"] for k, x in tests.items()})
    require(set(cases) == set(families), "missing calibration")
    refusals = prior["refusal/trials.jsonl"]
    return dict(cases=cases, blocked_before_start=sum(not r["started"] for r in controls["scope_controls"]),
                separate_dev_abstain=sum(x["first"]["action"] == "abstain" for x in refusals),
                screened=prior["corpus/selection.json"]["summary"])


def audit_calls(data, locked):
    access = data["authority.json"]
    pause = data["intermission/state.json"]
    steps = data["authorized-steps.json"]
    require(access["only"] == pause["only"] == "VI-final" and access["workers"] == 1
            and access["models"] == MODELS and access["series"] == locked["series"]
            and access["plan_sha256"] == data["tables/freeze.json"]["plan_sha256"], "operations")
    require(access["operations"]["gates"] == pause["gates"] == dict.fromkeys(MODELS, "owner_hold"),
            "gate state")
    ordered = sorted(data["tables/calls.jsonl"], key=lambda r: r["sent"])
    calls = index(ordered, "dispatch_id")
    for field in ("receipt", "response", "assignment_id"):
        index(ordered, field)
    paused = data["intermission/calls.jsonl"]
    require(len(ordered) == locked["confirmed"] == 361 and len(paused) == pause["calls"] == 180
            and ordered[:len(paused)] == paused and pause["first_submissions"] == 0
            and not pause["grade_started"] and len(steps) == access["cap_checks"] == 181, "pause")
    pending = data["intermission/pending.jsonl"]
    require(len(pending) == 60 and {x["dispatch_id"] for x in pending}
            == {x["dispatch_id"] for x in ordered[180:240]}, "pending roster")
    for p in pending:
        r = calls[p["dispatch_id"]]
        for k, val in p.items():
            if k not in ("state", "sent", "finished", "wire_sha256"):
                require(val == r[k], "pending input mismatch")
        require(p["step"] == 3 and p["state"] == "prepared" and p["sent"] is None, "pending state")
    spent = dict.fromkeys(MODELS, Decimal(0))
    last = access["approved"]
    for i, r in enumerate(ordered):
        res, model = r["result"], MODELS[r["role"]]
        cost = Decimal(res["price"]["usd"])
        require(last <= r["sent"] <= r["finished"] <= access["closed"]
                and r["prepared"] <= r["sent"] and r["attempt"] == 1 and r["repeat"] == 0
                and r["study"] == "VI" and r["phase"] == "work"
                and r["wire_sha256"] == r["body_sha256"], "order or wire")
        require(model == res["model"] == r["requested_model"] and res["effort"] == "xhigh"
                and res["http"] == 200 and res["profile_match"] and res["format_valid"]
                and res["status"] == "completed" and res["transport"] == "received"
                and r["state"] == "terminal", "call status")
        if i >= len(paused):
            step = steps[i-len(paused)]
            require(max(last, access["resumed"]) <= step["at"] <= r["sent"]
                    and step["dispatch"] == r["dispatch_id"] and step["body"] == r["body_sha256"]
                    and step["role"] == r["role"] and step["prior_confirmed"] == i
                    and Decimal(step["prior_spent"]) == sum(spent.values())
                    and all(Decimal(step["by_role_spent"][k]) == spent[k] for k in spent)
                    and cost <= Decimal(step["estimated_high_usd"]), "continuation ledger")
        spent[r["role"]] += cost
        last = r["finished"]
    repeated_body = Counter(r["body_sha256"] for r in ordered)
    duplicate_steps = {r["step"] for r in ordered if repeated_body[r["body_sha256"]] > 1}
    for r in data["charges.json"]["groups"]:
        require(spent[r["role"]] == Decimal(r["total_usd"]), "invoice projection")
    require(ordered[179]["finished"] <= pause["at"] < access["resumed"], "pause order")
    return calls, dict(sent=len(calls), unique_bodies=len({r["body_sha256"] for r in ordered}),
                       prior=len(paused), resumed=len(steps), resumed_prepared=len(pending),
                       held_III_declared=access["III_held_queues"],
                       duplicate_body_steps=sorted(duplicate_steps),
                       amounts={k: str(v) for k,v in spent.items()}, limit_public=access["payer_limit_published"],
                       command_exits={q["label"]: q["exit"] for q in data["commands.json"] if q["exit"]})


def timing(data):
    clock = data["first-submissions.json"]
    ns = clock["rows"].values()
    latest = max(x["first_ns"] for x in ns)
    first_grade = min(x["grade_ns"] for x in ns)
    grade = next(x for x in data["commands.json"] if x["label"] == "vi-final/grade")
    require(abs(int(datetime.fromisoformat(grade["started"]).timestamp()*1e9) - clock["grade_started"]) < 1000,
            "grade command")
    return dict(last_first_to_grade_start_ns=clock["grade_started"] - latest,
                grade_start_to_pin_file_ns=clock["all_pinned"] - clock["grade_started"],
                pin_file_to_first_grade_ns=first_grade - clock["all_pinned"])


def trajectories(data, calls, locked, controls):
    roster, pins = data["tables/roster.json"], data["tables/pins.json"]
    initial = data["tables/freeze.json"]
    first = data["first-submissions.json"]
    require(digest(roster) == initial["roster_sha256"]
            and locked["first_submissions"] == first["pin_file"] == locked["files"]["tables/pins.json"],
            "roster or pins")
    raw = index(data["tables/trials.jsonl"], "label")
    require(set(raw) == set(roster) == set(pins) == set(first["rows"]), "trial set")
    before = index(data["intermission/actions.jsonl"], "dispatch")
    groups, used = {}, set()
    for label, x in raw.items():
        spec, final = roster[label], x["first"]
        role, family, arm = spec["role"], spec["project"], spec["branch"]
        require(spec["world"] == controls["cases"][family]["case"] and not x["control"], "case")
        require(final["label"] == label and digest(final) == pins[label] == first["rows"][label]["first"],
                "first receipt")
        require(x["records"] == (0 if arm in ("EMPTY","LOCAL") else 4), "history size")
        if not x["records"]:
            require(x["history_sha256"] == digest([]), "empty history")
        prev, series = None, []
        for i, a in enumerate(x["actions"]):
            dispatch = a["dispatch"]
            require(dispatch not in used, "reused call")
            used.add(dispatch)
            c = calls[dispatch]
            require(c["parent"] == prev and c["step"] == i and c["receipt"] == a["receipt"]
                    and all(c[k] == spec[k] for k in ("study","project","world","branch","role","phase"))
                    and (i or c["body_sha256"] == spec["body_hash"]), "trajectory binding")
            if i < 3:
                b = before[dispatch]
                require((b["label"], b["step"], b["action"]) == (label, i, a["action"])
                        and all(b[k+"_sha256"] == a[k] for k in ("output","patch","record","receipt")),
                        "interrupted action")
            require(a["action"] in ("read","edit","test","submit")
                    and (a["action"] == "submit") == (i == len(x["actions"])-1), "submission order")
            prev = dispatch
            series.append(c)
        begin, end = x["actions"][0], x["actions"][-1]
        require(final["patch_sha256"] == end["patch"] != digest({}) and end["dispatch"] == final["dispatch"]
                and final["record_sha256"] == end["record"] and final["step"] == len(series)-1
                and final["action"] == end["action"], "pinned patch")
        require(begin["action"] == x["probe"]["action"] and begin["output"] == x["probe"]["output_sha256"],
                "first probe")
        if x["accepted"]:
            require(x["visible"] and x["hidden"] and x["proof"] and x["reason"] == "ok", "admission flags")
        k = role, family, arm
        require(k not in groups, "duplicate arm")
        groups[k] = (x, spec, series)
    require(set(groups) == set(product(MODELS, controls["cases"], ARMS))
            and used == set(calls) and set(before) <= used, "coverage")
    return groups


def usage(series):
    counts = [c["result"]["usage"] for c in series]
    return dict(calls=len(series), input=sum(u["input_tokens"] for u in counts),
                cached=sum(u["input_tokens_details"]["cached_tokens"] for u in counts),
                output=sum(u["output_tokens"] for u in counts),
                usd=str(sum(Decimal(c["result"]["price"]["usd"]) for c in series)))


def visible_trace(x):
    # Аргументы инструментов не раскрыты. Не сравниваем квитанции разных сессий как действия.
    return [(a["action"], a["output"], a["patch"]) for a in x["actions"]]


def compact(trial):
    x, spec, series = trial
    return dict(label=x["label"][:12], history=x["history_sha256"][:12], records=x["records"],
                body=spec["body_hash"][:12], accepted=x["accepted"], useful=x["probe"]["useful"],
                passed_visible=x["visible"], passed_hidden=x["hidden"], proof=bool(x["proof"]),
                tools=[(op, out[:12], patch[:12]) for op, out, patch in visible_trace(x)],
                patch=x["first"]["patch_sha256"][:12], usage=usage(series))


def first_change(a, b):
    return next((i for i, (x,y) in enumerate(zip_longest(a,b)) if x != y), None)


def contrast(left, right):
    x, sx, cx = left
    y, sy, cy = right
    tx, ty = visible_trace(x), visible_trace(y)
    return dict(memory_same=x["history_sha256"] == y["history_sha256"],
                first_body_same=sx["body_hash"] == sy["body_hash"],
                body_diff=first_change([c["body_sha256"] for c in cx], [c["body_sha256"] for c in cy]),
                first_probe_same=x["probe"] == y["probe"],
                tool_diff=first_change(tx,ty),
                operation_diff=first_change([t[0] for t in tx], [t[0] for t in ty]),
                final_patch_same=x["first"]["patch_sha256"] == y["first"]["patch_sha256"],
                acceptance=str(int(x["accepted"])) + str(int(y["accepted"])))


def analyse(role, families, groups, data):
    panel, details, totals = {}, {}, {}
    original = data["tables/freeze.json"]["inputs"]
    planned = {(s["group"][0], s["group"][2]):s for s in original}
    require(len(planned) == len(original) == 12, "planned contrasts")
    for f in families:
        sample = {a: groups[role,f,a] for a in ARMS}
        require(len({x[1]["task_digest"] for x in sample.values()}) == 1, "task differs")
        snap = planned[f,role]
        require(snap["group"][1] == sample["FULL"][1]["world"], "frozen case")
        require(snap["identical_bodies"] == (sample["FULL"][1]["body_hash"] == sample["SQL"][1]["body_hash"]),
                "frozen body comparison")
        panel[f] = dict(first_different_record=snap["first_different_record"],
                        same_non_memory_declared=snap["same_non_memory"],
                        arms={a: compact(x) for a,x in sample.items()})
    for a,b in combinations(ARMS,2):
        pairs = {f:contrast(groups[role,f,a], groups[role,f,b]) for f in families}
        matrix = Counter(p["acceptance"] for p in pairs.values())
        diff = {f:int(p["acceptance"][0])-int(p["acceptance"][1]) for f,p in pairs.items()}
        tail_mean = Fraction(sum(diff[f] for f in PEERS), len(PEERS))
        head = [q for f,q in diff.items() if f not in PEERS]
        pair = a + "-" + b
        details[pair] = dict(n=len(pairs), accepted={k:matrix[k] for k in ("00","01","10","11")},
            delta6=str(Fraction(sum(diff.values()),len(diff))),
            delta4_owner=str((sum(head)+tail_mean)/(len(head)+1)),
            delta3_without_owner=str(Fraction(sum(head),len(head))),
            same_start=sum(p["first_body_same"] for p in pairs.values()),
            same_probe=sum(p["first_probe_same"] for p in pairs.values()),
            same_trace=sum(p["tool_diff"] is None for p in pairs.values()),
            same_patch=sum(p["final_patch_same"] for p in pairs.values()),
            first_visible_diff={f:p["tool_diff"] for f,p in pairs.items()},
            first_type_diff={f:p["operation_diff"] for f,p in pairs.items()},
            first_body_diff={f:p["body_diff"] for f,p in pairs.items()},
            same_history=sum(p["memory_same"] for p in pairs.values()))
    for a in ARMS:
        series = [c for f in families for c in groups[role,f,a][2]]
        totals[a] = dict(usage=usage(series), accepted=sum(panel[f]["arms"][a]["accepted"] for f in families),
                         useful=sum(panel[f]["arms"][a]["useful"] for f in families))
    # Сводка автора используется только после расчёта по траекториям.
    published = data["tables/summary.json"][role]
    require(all(published["paired"][k] == row["accepted"] for k,row in details.items())
            and all(published["arms"][k]["passed"] == row["accepted"] for k,row in totals.items()),
            "reported summary mismatch")
    return dict(model=MODELS[role], family_order=families, totals=totals, pairs=details, panel=panel)


def run(root):
    data, prior, temporal, locked = inputs(root)
    families = sorted(data["tables/families.json"])
    require(families == [f"vf-{n:02}" for n in range(3,9)], "families")
    controls = calibration(prior, temporal, families)
    calls, execution = audit_calls(data, locked)
    groups = trajectories(data, calls, locked, controls)
    states = Counter(a["action"] for x,_,_ in groups.values() for a in x["actions"])
    families_equal_probe = sum(len({x["probe"]["output_sha256"] for x,s,_ in groups.values()
                                    if s["project"]==f}) == 1 for f in families)
    repeated_edits = sum(sum(a["action"]=="edit" for a in x["actions"])>1 for x,_,_ in groups.values())
    patches = {x["first"]["patch_sha256"] for x,_,_ in groups.values()}
    return dict(packet=SEAL, locked_files=len(locked["files"]), execution=execution,
                timing=timing(data), trials=len(groups), operations=states, unique_final_patches=len(patches),
                equal_first_output_families=families_equal_probe, multiple_edits=repeated_edits,
                calibration=controls, arms=list(ARMS), owner_cluster=list(PEERS),
                roles={r:analyse(r,families,groups,data) for r in MODELS})


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -I -S -B -X utf8 script.py DATA_DIR")
    print(json.dumps(run(Path(sys.argv[1])), ensure_ascii=False, sort_keys=True, indent=2))
