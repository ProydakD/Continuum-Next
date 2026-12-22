"""V1: compare only the saved selection and its independent local replay; stdlib only."""
import gzip
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEFT = HERE / "artifacts/continuum3-v2/selection"
RIGHT = HERE / "repro"
CODE = HERE / "experiments/continuum3_v2"
PARTS = ["m31", "m74", "m91", "m92"]
NAMES = ["base", *PARTS, *(p + "-off" for p in PARTS)]
N = 24
CLOCKS = {"ns", "wall_ns", "parse_ns", "cycle_ns", "memo_ns", "cycle_ms", "wall_seconds"}
ALLOC = {"allocated_bytes", "peak"}
METRICS = ("measurements", "redundant", "checks", "evaluations", "lines")


def get(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def canonical(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(v):
    return sha256(canonical(v).encode("utf-8")).hexdigest()


def check(condition, *where):
    if not condition:
        raise ValueError(where)


def stable(v, measurements):
    if isinstance(v, list):
        return [stable(x, measurements) for x in v]
    if not isinstance(v, dict):
        return v
    result = {}
    for key in sorted(v):
        if key in CLOCKS | ALLOC:
            measurements.append((key, v[key]))
        else:
            result[key] = stable(v[key], measurements)
    return result


def canon_events(t):
    # Compare task relationships, rather than actual random task handles.
    ids = {e["task_id"]: e["seq"] for group in ("base", "recovery")
           for e in t["receipts"][group]["events"] if e["action"] == "created"}
    for ep in t["episodes"] + [t["recovery"]]:
        ep["task"] = ids[ep["task"]]
    for group, receipt in t["receipts"].items():
        receipt["audit"].pop("anchor")
        events = receipt["events"]
        for e in events:
            for k in ("at", "previous", "digest"):
                e.pop(k)
            e["task_id"] = ids.get(e["task_id"], e["task_id"])
            if e["action"] == "rule_published":
                origin = e["payload"]["rule"]["origin"]
                origin["task_id"] = ids[origin["task_id"]]
                origin.pop("head")
        if group not in ("changed", "neighbor"):
            continue
        change = t["change" if group == "changed" else "neighbor_change"]
        plan = change.pop("plan")
        check(len(events) == change["tasks"], "review count")
        # A batch header is attached to the first review, independently of task order.
        receipt["positions"] = [e.pop("seq") for e in events]
        receipt["batch"] = {k: events[0]["payload"].pop(k) for k in ("count", "restored", "retired")}
        for i, e in enumerate(events):
            check(e["payload"].pop("review_id") == plan, "review id")
            check(e.pop("request_key") == ("impact:" + plan if not i else None), "impact")
        events.sort(key=lambda e: str(e["task_id"]))


def signature(row):
    t = row["trajectory"]
    evidence = [{k: ep.get(k) for k in ("commit", "forecast", "rows", "outcome", "rule")}
                for ep in t["episodes"] + [t["recovery"]]]
    answers = {}
    for mode in ("fixed", "own"):
        groups = dict(all=row[mode]["readings"], **row[mode]["limited"])
        answers[mode] = {limit: {k: r["response"]["answer"] for k, r in panel.items()}
                         for limit, panel in groups.items()}
    return digest([evidence, answers])


def scope(r):
    return {k: r[k] for k in ("source", "version", "environment")}


def grounded(reading, trace, arm):
    # Use saved expected ID/pair; independently check typed response and exact evidence.
    a = reading["response"]["answer"]
    s = reading["score"]
    if a["action"] == "RECHECK":
        ok = False
    else:
        episodes = trace["episodes"].copy()
        if arm == "recovery":
            i, = [i for i, ep in enumerate(episodes) if ep["rows"][0]["source"] == trace["change"]["source"]]
            episodes[i] = trace["recovery"]
        bindings = [scope(ep["rows"][0]) for ep in episodes]
        ids = sorted(r["id"] for ep in episodes for r in ep["rows"])
        ok = (a["action"] == s["expected"] and canonical(a["pair"]) == canonical(s["expected_pair"])
              and a["bindings"] == bindings and sorted(a["basis"]) == ids and a["next_source"] == "")
    check(ok == s["goal_ok"], "goal", arm, a, s)
    return int(ok)


def compute(rows, shared, name, limits):
    own, fixed, costs = Counter(), Counter(), Counter()
    retained = selective = stale = 0
    calls = []
    worlds_c = []
    for row, ref in zip(rows, shared, strict=True):
        t = row["trajectory"]
        for mode, trace, totals in (("fixed", ref, fixed), ("own", t, own)):
            panel = row[mode]
            check(set(panel["limited"]) == {"1", "0"} and len(panel["readings"]) == 12, "panel")
            for arm, read in panel["readings"].items():
                totals[arm] += grounded(read, trace, arm)
                stale += read["score"]["stale_use"]
                calls.append(read["response"])
            for bound, arms in panel["limited"].items():
                check(set(arms) == set("ABCDE"), "limited")
                for arm, read in arms.items():
                    grounded(read, trace, arm)
                    stale += read["score"]["stale_use"]
                    check(read["response"]["inferences"] <= int(bound), "budget", bound, arm)
                    calls.append(read["response"])
        r = row["own"]["readings"]
        worlds_c.append(int(r["C"]["score"]["goal_ok"]))
        src = t["change"]["source"]
        a = r["changed"]["response"]["answer"]
        live = t["changed"]["rules"]
        kept = (len(live) == 1 and live[0]["source"] != src and [scope(live[0])] == a["bindings"]
                and sorted(live[0]["basis"]) == sorted(a["basis"]))
        retained += kept
        selective += kept and a["next_source"] == src and a["action"] == "RECHECK" and not a["pair"]
        path = [r[arm]["response"] for arm in ("C", "changed", "recovery")]
        costs["checks"] += sum(call["inferences"] for call in path)
        for ep in t["episodes"] + [t["recovery"]]:
            costs["measurements"] += len(ep["rows"])
            costs["redundant"] += not ep["status"]["distinguishing"]
            check(not ep["skipped"] and ep["outcome"] in ("verified", "inconclusive"), "episode")
            check(ep["commit"]["cost"] == {"probe": 1, "calibration": 1}, "probe/calibration")
            path.extend([ep["choose"], ep["publish"]])
        calls.extend(path[3:])
        costs["calls"] += len(path)
        for k in ("lines", "evaluations", "inferences", "input_bytes", "output_bytes"):
            costs[k] += sum(c[k] for c in path)
        check(row["wall_ns"] <= limits["wall_per_world_seconds"] * 1e9, "worker wall", name)
    check(len(calls) == N * 50, "call count")
    for field, cap in [("ns", limits["max_seconds"] * 1e9), ("lines", limits["max_lines"]),
                       ("allocated_bytes", limits["max_allocated_bytes"]), ("output_bytes", limits["max_reply_bytes"])]:
        check(max(c[field] for c in calls) <= cap, name, field)
    check(stale == 0, "stale")
    source = CODE / ("public.py" if name == "base" else f"candidates/{name.removesuffix('-off')}.py")
    return dict(own=own, fixed=fixed, retained=retained, changed=selective, stale=stale, path=costs,
                source_bytes=source.stat().st_size, C_vector="".join(map(str, worlds_c)),
                signature=digest([signature(r) for r in rows]))


def compare():
    plan = get(LEFT / "plan.json")
    check(plan == get(RIGHT / "plan.json") and plan["split"] == "selection", "plan")
    check(len(plan["worlds"]) == N and plan["participants"] == PARTS, "design")
    check(Counter(w["world"]["changed_index"] for w in plan["worlds"]) == {0: 12, 1: 12}, "balance")
    runs = [get(d / "result.json") for d in (LEFT, RIGHT)]
    check(digest(stable(runs[0], [])) == digest(stable(runs[1], [])), "summary")
    check(all(r["plan"] == digest(plan) and r["records"] == 240 and r["api_calls"] == 0 for r in runs), "header")
    by_name = {k: [] for k in ["shared", *NAMES]}
    expected = {f"w{i:03}-{k}.json.gz" for k in by_name for i in range(N)}
    for d in (LEFT, RIGHT):
        check({p.name for p in d.glob("w*.json.gz")} == expected, "files", d)
    noise = Counter()
    seen = Counter()
    reversals = []
    two_event_reviews = 0
    stable_hashes = []
    for i in range(N):
        world = []
        for label in by_name:
            filename = f"w{i:03}-{label}.json.gz"
            header = dict(world=i, variant=label, plan=digest(plan))
            pair = []
            times = [[], []]
            order = []
            for folder, elapsed in zip((LEFT, RIGHT), times):
                doc = get(folder / filename)
                row = doc["result"]
                check(doc == dict(header, result=row, checksum=digest([header, row])), "record", filename)
                check("failure" not in row, "worker", filename)
                tr = row.get("trajectory", row)
                order.append([e["revision"] for e in tr["receipts"]["changed"]["events"]])
                canon_events(tr)
                pair.append(digest(stable(row, elapsed)))
            check(pair[0] == pair[1], "deterministic record", filename)
            world.append(pair[0])
            two_event_reviews += len(order[0]) == 2
            if order[0] != order[1]:
                check(order[0] == order[1][::-1], "review order", filename)
                reversals.append(filename)
            for (field, a), (field_b, b) in zip(*times, strict=True):
                check(field == field_b, "clock key", filename)
                seen[field] += 1
                noise[field] += a != b
            by_name[label].append(row)
        stable_hashes.append(digest(world))
    supplied = runs[1]["summary"]
    metrics = {}
    for name in NAMES:
        off = name.endswith("-off")
        table = supplied[name.removesuffix("-off")]
        shown = table["disabled"] if off else table
        calc = compute(by_name[name], by_name["shared"], name, plan["limits"])
        for k in ("own", "fixed"):
            check(calc[k] == shown[k]["goals"], name, k)
        for k in ("retained", "changed"):
            check(calc[k] == shown[k], name, k)
        check(all(shown["path"][k] == v for k, v in calc["path"].items()), name, "costs")
        check(not shown["bad_operations"] and not shown["path"]["skipped"], name, "operations")
        if off:
            check(table["ablation_ok"] and calc["signature"] == metrics["base"]["signature"], "ablation", name)
            check(all(signature(x) == signature(y) for x, y in zip(by_name[name], by_name["base"])), "off", name)
        else:
            check(calc["signature"] == shown["signature"] and calc["source_bytes"] == shown["source_bytes"], name)
        metrics[name] = calc

    baseline = metrics["base"]
    eligible = []
    for name in PARTS:
        m = metrics[name]
        for mode, keys in [("own", ("E", "neighbor", "transfer", "recovery")), ("fixed", ("C", "E", "transfer"))]:
            check(all(m[mode][k] >= baseline[mode][k] for k in keys), name, mode, "regression")
        check(all(m[key] >= baseline[key] for key in ("retained", "changed")), name, "change")
        gain = m["own"]["C"] - baseline["own"]["C"]
        excluded = [] if gain * 10 >= N else ["gain below threshold"]
        check(excluded == supplied[name]["excluded"], name, "exclusions")
        m["excluded"] = excluded
        pairs = Counter(a + b for a, b in zip(m["C_vector"], baseline["C_vector"]))
        m["vs_base"] = dict(wins=pairs["10"], losses=pairs["01"], ties=pairs["00"] + pairs["11"])
        check(all(supplied[name]["vs_base"][k] == v for k, v in m["vs_base"].items()), name, "pairs")
        if not excluded:
            key = [-m["own"]["C"], -m["retained"], -m["changed"], -m["own"]["recovery"],
                   *(m["path"][k] for k in METRICS), m["source_bytes"], name]
            eligible.append(key)
    order = [k[-1] for k in sorted(eligible)]
    check(order == runs[1]["eligible"] and order[0] == runs[1]["best"], "winner")
    return dict(plan=digest(plan), equal_records=len(expected), world_hashes=stable_hashes,
                result_sha256=[sha256((d / 'result.json').read_bytes()).hexdigest() for d in (LEFT, RIGHT)],
                two_event_reviews=two_event_reviews,
                worlds=N, equal_readings=N * len(NAMES) * 44, equal_off=N * len(PARTS),
                review_order_changes=len(reversals), first_order_change=reversals[:1],
                variable_fields=dict(changed=noise, total=seen),
                wall_seconds=[{k: row["wall_seconds"] for k, row in r["summary"].items()} for r in runs],
                peak_bytes=[{k: row["path"]["peak"] for k, row in r["summary"].items()} for r in runs],
                eligible=order, best=order[0], metrics=metrics)


if __name__ == "__main__":
    report = compare()
    (HERE / "comparison.json").write_text(canonical(report) + "\n", encoding="utf-8", newline="\n")
    print(canonical({k: v for k, v in report.items() if k not in ("metrics", "world_hashes")}))
