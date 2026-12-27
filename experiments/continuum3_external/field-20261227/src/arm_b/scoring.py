"""Автономная оценка. Только исходные назначения, попытки и независимый ключ."""
from collections import Counter, defaultdict
from functools import cache
from math import ceil, isclose, isfinite
from statistics import fmean, median

from src.paired import aggregate
from .block import ARMS, CONTROLS, PHASES
from .clients import CLIENTS, canonical, digest
from .diagnostics import pack_oracle
from .recovery import PACKS
from .trial import KEY, LAB, plan_paths, read, validate_attempts, write

solutions = cache(pack_oracle)


def cost(attempts):
    if not attempts or attempts[-1]["status"] != "ok" or any(a["status"] == "interrupted" for a in attempts):
        raise ValueError("uncompleted block, no numerical admission")
    last = attempts[-1]["metrics"]
    phases = last["phases_ms"]
    if not (set(phases) == set(PHASES) and all(v > 0 and isfinite(v) for v in phases.values())
            and isclose(sum(phases.values()), last["elapsed_ms"], abs_tol=1e-8)
            and isclose(phases["baseline"] + phases["record"], last["setup_ms"], abs_tol=1e-8)):
        raise ValueError("incomplete cost")
    return sum(a["metrics"]["elapsed_ms"] for a in attempts)


def audit(attempts, oracle):
    elapsed = cost(attempts)
    row = attempts[-1]
    ev, m = row["evidence"], row["metrics"]
    if (canonical(ev["before"]) != canonical(oracle["before"])
            or canonical(ev["after"]) != canonical(oracle["after"])
            or digest(ev["before"]) != ev["origin"]["snapshot"]
            or digest(ev["after"]) != ev["new_scope"]["snapshot"]):
        raise ValueError("different source snapshot")
    baseline, fresh, actions = ev["baseline"], ev["fresh"], ev["actions"]
    if (baseline.keys() != CLIENTS.keys() or oracle["clients"].keys() != CLIENTS.keys()
            or m["client_after"] != len(fresh) or m["client_before"] != len(CLIENTS)
            or m["client_instrumented"] != len(ev["receipts"]) or m["packs"] != len(ev["jobs"])
            or m["probe_calls"] != 8 or m["supplier_calls"] != 2):
        raise ValueError("bad roster or missing calls")
    changed, missed, false_use, wrong, extra = [], [], [], [], []
    for name, result in oracle["clients"].items():
        if (canonical(baseline[name]["value"]) != canonical(result["before"]) or baseline[name]["error"]
                or result["changed"] != (canonical(result["before"]) != canonical(result["after"]))):
            raise ValueError("different initial output or inconsistent oracle")
        if result["changed"]:
            changed.append(name)
            if name not in fresh:
                missed.append(name)
            if actions.get(name) == "preserve":
                false_use.append(name)
        elif name in fresh:
            extra.append(name)
        expected = "invalidate" if result["changed"] else "preserve"
        final = fresh.get(name, baseline[name])
        if (actions.get(name) != expected or final["error"]
                or canonical(final["value"]) != canonical(result["after"])):
            wrong.append(name)

    reasons = []
    if fresh.keys() != {name for job in ev["jobs"] for name in PACKS[job]} or not set(ev["goals"]) <= fresh.keys():
        reasons.append("incomplete_coverage")
    if row["arm"] in {"paths", "joint", "receipt100"}:
        tickets = ev["receipts"]
        required = (tickets.keys() != CLIENTS.keys()
                    or any(not ticket["reads"] or ticket["origin"] != ev["origin"]
                           or canonical(ticket["observed"]) != canonical(baseline[name])
                           for name, ticket in tickets.items()))
        if required and not ev["fallback"]:
            reasons.append("silent_unobserved_access")
    if ev["fallback"] and (fresh.keys() != CLIENTS.keys() or ev["jobs"] != ["all"]):
        reasons.append("missing_fallback")
    if len(attempts) > 1 and "technical_retry" not in ev["fallback"]:
        reasons.append("missing_technical_fallback")
    if row["arm"] in {"joint", "basis"} and not ev["fallback"]:
        expected = solutions(tuple(sorted(ev["goals"])))
        if expected != ev["plan"]["plans"] or expected[0]["checks"] != ev["jobs"]:
            reasons.append("invalid_repair")
    if row["arm"] == "stock":
        needed = sorted(key for key, names in PACKS.items() if set(names) & set(ev["goals"]))
        if needed != ev["plan"].get("options"):
            reasons.append("different_stock_menu")
    critical = bool(missed or wrong or false_use or reasons)
    return dict(**{k: row[k] for k in (*KEY, "arm", "session_id", "cache")}, elapsed_ms=elapsed,
                attempts=len(attempts), setup_ms=m["setup_ms"], phases_ms=m["phases_ms"],
                h10_ms=elapsed - 0.9 * m["setup_ms"], cache_setup_ms=m["cache_setup_ms"],
                changed=changed, missed=missed, false_use=false_use, wrong=wrong, critical=critical,
                reasons=reasons, extra=extra, reruns=len(fresh), packs=m["packs"],
                instrumented=m["client_instrumented"], fallback=ev["fallback"],
                request_only=ev["request_only"], input_bytes=m["input_bytes"], output_bytes=m["output_bytes"])


def distribution(values):
    return dict(n=len(values), median=median(values), p95=sorted(values)[ceil(len(values)*0.95)-1],
                mean=fmean(values), total=sum(values), minimum=min(values), maximum=max(values))


def macro(rows, value):
    by_event = defaultdict(list)
    for row in rows:
        by_event[row["family"], row["event"]].append(value(row))
    by_family = defaultdict(list)
    for (family, event), measurements in sorted(by_event.items()):
        by_family[family].append(fmean(measurements))
    effects = {k: fmean(v) for k, v in by_family.items()}
    leave = {k: fmean(val for j, val in effects.items() if j != k) if len(effects) > 1 else None
             for k in effects}
    return dict(macro=fmean(effects.values()), per_family=effects, omit_family=leave,
                range=[min(effects.values()), max(effects.values())],
                winning_families=sum(v > 0 for v in effects.values()), pairs=len(rows))


def profile(rows):
    reruns = sum(row["reruns"] for row in rows)
    extras = sum(len(row["extra"]) for row in rows)
    fallbacks = [r for r in rows if r["fallback"]]
    result = dict(critical=sum(row["critical"] for row in rows), reruns=reruns,
                  changed=sum(len(row["changed"]) for row in rows), clients=len(CLIENTS)*len(rows),
                  extra=extras, extra_share=extras/reruns if reruns else None,
                  fallback=len(fallbacks), fallback_share=len(fallbacks)/len(rows),
                  worst_fallback=max(fallbacks, key=lambda x: x["elapsed_ms"], default=None),
                  fallback_reasons=dict(Counter(reason for r in fallbacks for reason in r["fallback"])),
                  packs=sum(row["packs"] for row in rows), retries=sum(row["attempts"]-1 for row in rows),
                  instrumented=sum(row["instrumented"] for row in rows),
                  misses=sum(len(row["missed"]) for row in rows),
                  wrong=sum(len(row["wrong"]) for row in rows),
                  false_use=sum(len(row["false_use"]) for row in rows),
                  request_only=sum(len(row["request_only"]) for row in rows),
                  input_bytes=sum(row["input_bytes"] for row in rows),
                  output_bytes=sum(row["output_bytes"] for row in rows))
    for label in ("all", "cold", "warm"):
        subset = [r for r in rows if label == "all" or r["cache"] == label]
        result[label] = dict(time=macro(subset, lambda r: r["elapsed_ms"]),
                             elapsed_ms=distribution([r["elapsed_ms"] for r in subset]),
                             setup_ms=distribution([r["setup_ms"] for r in subset]),
                             cache_setup_ms=distribution([r["cache_setup_ms"] for r in subset]),
                             h10_ms=distribution([r["h10_ms"] for r in subset]),
                             phases_ms={key: distribution([r["phases_ms"][key] for r in subset]) for key in PHASES})
    return result


def compare(rows, candidate, control, measure="elapsed_ms", state="all"):
    values = defaultdict(dict)
    for row in rows:
        if state == "all" or row["cache"] == state:
            key = tuple(row[k] for k in KEY)
            values[key][row["arm"]] = row
    pairs = []
    for key, block in sorted(values.items()):
        a, b = block[candidate], block[control]
        pairs.append(dict(**dict(zip(KEY, key)), candidate=a[measure], control=b[measure],
                          candidate_critical=a["critical"], control_critical=b["critical"]))
    effect = macro(pairs, lambda r: 1 - r["candidate"] / r["control"])
    return effect, pairs


def verdict(arms, effects, control):
    primary = effects[control]["all"]
    families = len(primary["per_family"])
    if arms[control]["critical"] or arms["full"]["critical"]:
        return "blocked"
    if arms["joint"]["critical"] or (families >= 3 and primary["macro"] <= 0):
        return "reject"
    if (families >= 3 and primary["macro"] >= .15 and primary["winning_families"] > families / 2
            and min(primary["omit_family"].values()) > 0
            and all(arms[k]["critical"] or effects[k]["all"]["macro"] > 0 for k in CONTROLS)):
        return "replicate"
    return "inconclusive"


def paired_effects(split, rows, out):
    effects = {}
    for control in ARMS:
        if control == "joint":
            continue
        overall, pairs = compare(rows, "joint", control)
        obs = out / (control + "-observed.jsonl")
        write(obs, pairs)
        checked = aggregate("B", plan_paths(split, control), obs)
        if not isclose(overall["macro"], checked["macro"], abs_tol=1e-10):
            raise ValueError("paired result mismatch")
        effects[control] = dict(all=overall, cold=compare(rows, "joint", control, state="cold")[0],
                                warm=compare(rows, "joint", control, state="warm")[0],
                                h10=compare(rows, "joint", control, measure="h10_ms")[0])
    return effects


def score_split(split, control, out):
    planned = read(plan_paths(split))
    folder = LAB / "raw" / (split + "_b")
    log = read(folder / "attempts.jsonl")
    starts = read(folder / "starts.jsonl")
    if [(r["session_id"], r["attempt"]) for r in log] != [(r["session_id"], r["attempt"]) for r in starts]:
        raise ValueError("unmatched starts")
    if [r["session_id"] for r in planned] != [r["session_id"] for r in log if r["attempt"] == 1]:
        raise ValueError("unexpected execution order")
    history = validate_attempts(planned, log)
    key = read(LAB / "corpus" / "oracle" / split / "b_key.jsonl")
    oracle = {(r["family"], r["event"]): r for r in key}
    if (len(oracle) != len(key) or set(oracle) != {(r["family"], r["event"]) for r in planned}
            or any(r["split"] != split for r in key)):
        raise ValueError("bad reference or roster")
    rows = [audit(history[r["session_id"]], oracle[r["family"], r["event"]]) for r in planned]
    write(out / "scores.jsonl", rows)
    arms = {arm: profile([r for r in rows if r["arm"] == arm]) for arm in ARMS}
    valid = [arm for arm in CONTROLS if not arms[arm]["critical"]]
    if split == "dev":
        control = min(valid, key=lambda a: (arms[a]["all"]["time"]["macro"], a))
    effects = paired_effects(split, rows, out)
    components = {"basis_vs_graph": compare(rows, "basis", "graph")[0],
                  "paths_vs_graph": compare(rows, "paths", "graph")[0],
                  "joint_vs_paths": effects["paths"]["all"],
                  "joint_vs_basis": effects["basis"]["all"]}
    noise = read(folder / "noise.jsonl")
    if len(noise) != len({r["family"] for r in rows}) * 8:
        raise ValueError("incomplete noise repetitions")
    noise_pairs = {}
    for pair in noise:
        ident = ":".join(pair[k] for k in ("phase", "family", "cache"))
        noise_pairs.setdefault(ident, []).append(pair["metrics"]["elapsed_ms"])
    if any(len(pair) != 2 for pair in noise_pairs.values()):
        raise ValueError("noise pairs")
    summary = dict(split=split, control=control, assignments=len(rows), attempts=len(log),
                   events=len(oracle), families=len({r["family"] for r in rows}),
                   unique_clients=len(CLIENTS)*len(oracle),
                   unique_changes=sum(c["changed"] for o in key for c in o["clients"].values()),
                   valid=valid, arms=arms, effects=effects, components=components,
                   noise=dict(pairs_ms=noise_pairs, equal_arm=compare(rows, "identical_full", "full")[0]),
                   verdict=verdict(arms, effects, control) if split == "heldout" else "development_only")
    write(out / "summary.json", [summary])
    print(f"B {split}: {len(rows)} assignments; control={control}; valid={valid}; "
          f"saving={effects[control]['all']['macro']:.4f}; {summary['verdict']}")
