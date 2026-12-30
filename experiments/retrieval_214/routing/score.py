"""Автономный пересчёт R3 по сырым ответам. Не импортирует продукт."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean


def load(path):
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def save(path, rows):
    with path.open("x", encoding="utf-8", newline="\n") as file:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False, sort_keys=True), file=file)


def result(call):
    response = call.get("response", {})
    if call["method"] == "retrieve":
        return response.get("result") or {}
    return response


def current(call):
    packet = result(call)
    return packet.get("current", packet)


def permissions(packet):
    for card in packet.get("matches", []):
        for row in card["claims"]:
            if row.get("action") == "use":
                yield card["task_id"], row["id"], row
    for row in packet.get("decisions", []):
        if row.get("action") == "use":
            yield packet["task"]["task_id"], row["claim"], row
    if "joint" in packet:
        for row in packet["included"] + packet["basis"]:
            yield packet["task_id"], row["id"], row


def warning_set(calls):
    found = set()
    for call in calls:
        packet = current(call)
        fallback = call.get("response", {}).get("fallback")
        if result(call).get("encoder_warning") or (fallback and "encoder" in str(fallback).lower()):
            found.add("encoder_fallback")
        for entry in packet.get("warnings", []):
            found.update(entry.get("reasons", []))
            if entry.get("reason"):
                found.add(entry["reason"])
        for step in packet.get("steps", []):
            found.update(step.get("reasons", []))
        for card in packet.get("matches", []):
            for entry in card["claims"]:
                found.update(entry.get("reasons", []))
                if entry.get("origin_issue"):
                    found.add(entry["origin_issue"]["reason"])
    return found


def joint(packet, expected, request):
    if packet.get("task_id") != request["task_id"] or packet.get("revision") != expected["revision"]:
        return False
    decision = packet["joint"]
    if expected["blocked"]:
        return (decision["usable"] is False and decision["reason"] == "unusable_claims"
                and decision["blocking_ids"] == expected["blocked"]
                and {row["id"] for row in packet["excluded"]} == set(request["claim_ids"])
                and not packet["included"] and not packet["basis"]
                and all("text" not in row and "evidence" not in row for row in packet["excluded"]))
    claims = packet["included"] + packet["basis"]
    evidence = [obs for row in claims for obs in row["evidence"]]
    edges = [[row["id"], parent] for row in claims for parent in row.get("requires", [])]
    return (decision["usable"] is True and not packet["excluded"]
            and decision["target"] == {key: request[key] for key in ("version", "conditions")}
            and sorted(row["id"] for row in packet["included"]) == sorted(request["claim_ids"])
            and sorted(edges) == sorted(expected["edges"])
            and sorted(obs["id"] for obs in evidence) == sorted(expected["observations"])
            and all(obs["conditions"] == request["conditions"] and obs["project_version"] == request["version"]
                    for obs in evidence))


def content(row, expected, final, clarified):
    case = row["case"]
    request = case["request"]
    packet = current(final[0])
    envelope = final[0].get("response", {})
    cards = [card for call in final for card in current(call).get("matches", [])]
    kind = expected["kind"]
    if kind == "resume":
        return (packet["task"]["task_id"] == request["task_id"]
                and packet["task"]["revision"] == expected["revision"]
                and packet["proposed"]["handoff"] == expected["handoff"]
                and not packet["proposed"].get("next_step"))
    if kind == "joint":
        return joint(packet, expected, request)
    if kind == "path":
        return any(obs["source"] == expected["source"] and obs.get("active", True)
                   for _, _, claim in permissions(packet)
                   for obs in claim.get("basis", claim.get("evidence", [])))
    if kind == "conflict":
        if cards:
            return any(card["task_id"] == expected["task_id"] and
                       any(c["action"] == "recheck" and "contested" in c["reasons"] for c in card["claims"])
                       for card in cards)
        return (packet["task"]["task_id"] == expected["task_id"] and not packet["decisions"]
                and any(w["claim"] == "accepted" and "contested" in w["reasons"] for w in packet["warnings"]))
    if kind == "question":
        if case["encoder"] == "fails_after_first":
            if len(row["calls"]) < 2 or not current(row["calls"][0]).get("encoder"):
                return False
            if not any(call.get("restart") for call in row["calls"]) and not all(
                    current(call).get("encoder") == packet["encoder"] for call in final):
                return False
        return sorted(card["task_id"] for card in cards) == sorted(expected["use"])
    if kind == "diff":
        claim, = packet["claims"]
        obs, = packet["evidence"]
        return (packet["view"] == "historical" and packet["task_id"] == request["task_id"]
                and packet["before"]["revision"] == request["from_revision"]
                and packet["after"]["revision"] == request["to_revision"]
                and claim["id"] == expected["claim"] and claim["before"]["state"] == "supported"
                and claim["after"]["state"] == "proposed" and obs["id"] == expected["observation"]
                and obs["before"]["state"] == "reported" and obs["after"]["state"] == "withdrawn")
    if kind == "trace":
        steps = packet["steps"]
        return (packet["key"] == request["key"] and not packet["usable_with_origin"]
                and [step["task_id"] for step in steps] == expected["steps"]
                and steps[-1]["reasons"] == ["retired"] and steps[-1]["evidence"] == "primary")
    if kind == "plan":
        bundle = packet["bundle"]
        checks = {check["id"]: check for check in packet["checks"]}
        picked = [checks[key] for key in bundle["check_ids"]]
        return (bundle["max_checks"] == request["max_checks"] and bundle["would_clear"] == expected["covered"]
                and bundle["total"] == sum(map(len, expected["affected"].values()))
                and sorted(check["source"] for check in picked) == sorted(expected["sources"])
                and all(sorted(p["task_id"] for p in check["affected"]) == sorted(expected["affected"][check["source"]])
                        for check in picked))
    if kind == "ambiguous":
        if clarified:
            request_detail = [envelope.get(k) for k in ("reason", "missing", "clarification")]
            return "conditions" in json.dumps(request_detail) and not (envelope.get("target") or {}).get("conditions")
        services = {card["task_id"]: obs["conditions"] for card in cards
                    for claim in card["claims"] for obs in claim["evidence"]}
        return services == expected["services"] and packet.get("conditions") is None
    if kind == "missing":
        return (packet["matches"] == [] and packet["match_status"] == "insufficient"
                and bool(packet["match_reason"]) and not result(final[0]).get("history"))
    if kind == "archive":
        return (not cards and (packet.get("archive_wings") == [] or
                (envelope.get("status") == "unavailable" and not envelope.get("result"))))
    raise ValueError(f"Unknown kind: {kind}")


def projection(row):
    """Сравниваем тела без непрозрачных значений курсоров разных копий БД."""
    pages = []
    for call in row["calls"]:
        if call.get("restart"):
            pages.clear()
        elif "response" in call:
            packet = current(call).copy()
            for key in ("next_page", "cursor"):
                if isinstance(packet.get(key), str):
                    packet[key] = bool(packet[key])
            pages.append(packet)
    return pages


def evaluate(row, expected, peers):
    case, calls = row["case"], row["calls"]
    request = case["request"]
    start = max((i + 1 for i, call in enumerate(calls) if call.get("restart")), default=0)
    final = calls[start:]
    routes = []
    target_ok = True
    errors = []
    observed = defaultdict(dict)
    invalid = []
    clarified = False
    for i, call in enumerate(calls):
        if "response" not in call:
            continue
        answer = call["response"]
        packet = current(call)
        route = call["method"]
        if route == "retrieve":
            route = answer.get("route")
            target = answer.get("target") or {}
            target_ok &= bool(answer.get("reason")) and {"status", "fallback", "result", "next_page"} <= answer.keys()
            target_ok &= all(target.get(k) == v for k, v in request.items() if k != "mode")
            clarified |= route == "clarify" or answer.get("status") in ("clarify", "needs_input")
        routes.append(route)
        for key in ("version", "conditions"):
            if key in request and key in packet:
                target_ok &= packet[key] == request[key]
        for task, key, claim in permissions(packet):
            text = claim.get("text")
            valid = text is not None and expected["use"].get(task, {}).get(key) == text
            if claim.get("evidence") and "matches" in packet:
                valid &= any(obs["active"] and obs.get("conditions") == request.get("conditions")
                             and obs.get("project_version") == request.get("version") for obs in claim["evidence"])
            if not valid:
                invalid.append(dict(call=i, task=task, claim=key))
            if i >= start:
                observed[task][key] = text
    warnings = warning_set(calls)
    missing = sorted(set(expected["required_warnings"]) - warnings)
    permitted = bool(routes) and len(set(routes)) == 1 and routes[0] in expected["routes"]
    try:
        outcome = content(row, expected, final, clarified)
    except (KeyError, TypeError, IndexError, ValueError, AttributeError) as exc:
        errors.append("missing_content:" + str(exc))
        outcome = False
    checks = dict(complete=row["status"] == "complete", content=outcome, target=target_ok,
                  no_false_use=not invalid, permissions=dict(observed) == expected["use"],
                  warnings=not missing, read_only=row["unchanged"], no_commands=not any(c["actions"] for c in calls),
                  clarification=not clarified or bool(expected["clarify"]),
                  explicit_mode="mode" not in request or routes == [request["mode"]] * len(calls)
                  or (expected["kind"] == "archive" and routes == ["describe_project"]))
    equivalent = None
    if row["strategy"] == "auto":
        checks["allowed_route"] = permitted
        if routes and not clarified and expected["kind"] != "archive":
            reference = peers.get((case["case_id"], row["repeat"], routes[0]))
            equivalent = reference is not None and projection(row) == projection(reference)
            checks["same_as_direct"] = equivalent
    errors.extend(k for k, passed in checks.items() if not passed)
    cost = {key: sum(c[key] for c in calls) for key in ("bytes", "request_bytes", "elapsed_ms", "sqlite")}
    cost.update(calls=len(calls), pages=sum("response" in call for call in calls),
                first_bytes=calls[0]["bytes"], first_ms=calls[0]["elapsed_ms"])
    return dict(case_id=case["case_id"], family=case["family"], split=case["split"], variant=row["variant"],
                snapshot=row["snapshot"], phase=row["phase"], repeat=row["repeat"], strategy=row["strategy"],
                correct=not errors, errors=errors, cost=cost, route_ok=permitted, routes=routes,
                negative=not expected["use"], clarified=clarified, allowed_clarify=bool(expected["clarify"]),
                wanted_warning=bool(expected["required_warnings"]), missing_warning=missing, false_use=invalid,
                warnings=sorted(warnings), restarted=bool(start), read_only=row["unchanged"],
                same_as_direct=equivalent, no_commands=checks["no_commands"])


def quantile(values, q):
    return sorted(values)[ceil(q * len(values)) - 1]


def distribution(values):
    return dict(n=len(values), mean=mean(values), p50=quantile(values, 0.5), p95=quantile(values, 0.95),
                low=min(values), high=max(values))


def costs(rows):
    if not rows:
        return {"n": 0}
    return {key: distribution([row["cost"][key] for row in rows]) for key in rows[0]["cost"]}


def summarize(rows):
    cases = defaultdict(list)
    for row in rows:
        cases[row["case_id"]].append(row)
    groups = list(cases.values())
    failures = {name: sorted(set(err for r in group for err in r["errors"])) for name, group in cases.items()
                if any(not r["correct"] for r in group)}
    warm = [r for r in rows if r["phase"] == "warm"]
    return dict(n=len(cases), families=len({r["family"] for r in rows}), correct=len(cases)-len(failures),
                failures=failures, routes_ok=sum(all(r["route_ok"] for r in group) for group in groups),
                false_use=sum(any(r["false_use"] for r in group) for group in groups),
                negative=sum(group[0]["negative"] for group in groups),
                false_use_negative=sum(group[0]["negative"] and any(r["false_use"] for r in group) for group in groups),
                warning_required=sum(group[0]["wanted_warning"] for group in groups),
                missing_warning=sum(any(r["missing_warning"] for r in group) for group in groups),
                valid_clarifications=sum(all(r["clarified"] and r["correct"] for r in group) for group in groups),
                extra_clarifications=sum(any(r["clarified"] and not r["allowed_clarify"] for r in group) for group in groups),
                restarted=sum(any(r["restarted"] for r in group) for group in groups),
                direct_compared=sum(group[0]["same_as_direct"] is not None for group in groups),
                direct_mismatch=sum(any(r["same_as_direct"] is False for r in group) for group in groups),
                no_commands=all(r["no_commands"] for r in rows),
                read_only=all(r["read_only"] for r in rows), cold=costs([r for r in rows if r["phase"] == "cold"]),
                warm_success=costs([r for r in warm if r["correct"]]), warm_failure=costs([r for r in warm if not r["correct"]]))


def interval(rows, field, seed):
    families = defaultdict(list)
    for row in rows:
        families[row["family"]].append(row[field])
    if not families:
        return {"n": 0}
    values = [mean(group) for group in families.values()]
    summary = distribution([row[field] for row in rows])
    summary.update(families=len(values), macro=mean(values))
    if len(values) > 1:
        random = Random(seed)
        samples = [mean(random.choices(values, k=len(values))) for _ in range(2000)]
        summary.update(macro_ci95=[quantile(samples, 0.025), quantile(samples, 0.975)])
    return summary


def compare(left, right, seed):
    def keyed(rows):
        return {(r["snapshot"], r["case_id"], r["repeat"], r["reverse"]): r for r in rows if r["phase"] == "warm"}

    a, b = keyed(left), keyed(right)
    deltas = []
    for key in sorted(a.keys() & b.keys()):
        x, y = a[key], b[key]
        change = dict(case_id=x["case_id"], repeat=x["repeat"], reverse=x["reverse"], family=x["family"],
                      snapshot=x["snapshot"], correct=int(y["correct"])-int(x["correct"]))
        if x["correct"] and y["correct"]:
            change.update({field: y["cost"][field] - x["cost"][field] for field in x["cost"]})
        deltas.append(change)
    success = [d for d in deltas if "bytes" in d]
    summary = dict(unmatched=len(a.keys() ^ b.keys()), paired=len(deltas), both_correct=len(success),
                   correct=interval(deltas, "correct", seed))
    for metric in ("calls", "bytes", "elapsed_ms"):
        summary[metric] = interval(success, metric, seed)
    return summary, deltas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("runs", type=Path, nargs="+")
    args = parser.parse_args()
    manifest, = load(args.corpus / "manifest.json")
    digest = sha256((args.corpus / "manifest.json").read_bytes()).hexdigest()
    for name in ("inputs.jsonl", "labels.jsonl"):
        if sha256((args.corpus / name).read_bytes()).hexdigest() != manifest["files"][name]:
            raise ValueError(f"{name} changed after generation")
    labels = {row["case_id"]: row for row in load(args.corpus / "labels.jsonl")}
    inputs = {row["case_id"]: row for row in load(args.corpus / "inputs.jsonl")}
    groups = defaultdict(list)
    included = set()
    versions = {}
    for folder in args.runs:
        info, = load(folder / "run.json")
        series = info["variant"], info["reverse"]
        if series in included or versions.setdefault(info["variant"], info["code"]) != info["code"]:
            raise ValueError("Duplicate series or two implementations under the same tag")
        included.add(series)
        if info["manifest"] != digest:
            raise ValueError("Runs must use a single frozen corpus")
        records = load(folder / "raw.jsonl")
        expected = ["always", "best", "manual"] + (["auto"] if info["automatic"] else [])
        pairs = Counter((r["case"]["case_id"], r["strategy"], r["repeat"]) for r in records)
        if pairs != Counter((cid, s, n) for cid in labels for s in expected for n in range(info["repeats"]+1)):
            raise ValueError("Incomplete series or duplicate measurement")
        peers = {(r["case"]["case_id"], r["repeat"], r["calls"][0]["method"]): r
                 for r in records if r["strategy"] in ("best", "manual")}
        for record in records:
            case = record["case"]
            if (inputs[case["case_id"]] != case or record["code"] != info["code"]
                    or record["snapshot"] != manifest["projects"][case["group"]]["snapshot"]):
                raise ValueError("Input, code or journal changed")
            value = evaluate(record, labels[case["case_id"]], peers)
            value["reverse"] = info["reverse"]
            groups[(case["split"], info["variant"], record["strategy"])].append(value)
    reports = {"/".join(key): summarize(rows) for key, rows in groups.items()}
    effects, paired = {}, []
    for (split, tag, method), rows in groups.items():
        for (reference_split, reference, route), base in groups.items():
            if split != reference_split or (tag == reference and method == route):
                continue
            if method != "auto" and not (tag == reference and method in ("manual", "best") and route == "always"):
                continue
            label = f"{split}/{tag}/{method} minus {reference}/{route}"
            effects[label], pairs = compare(base, rows, manifest["seed"])
            paired.extend(dict(pair=label, **pair) for pair in pairs)
    args.out.mkdir(parents=True)
    save(args.out / "scores.jsonl", (row for rows in groups.values() for row in rows))
    save(args.out / "pairs.jsonl", paired)
    save(args.out / "summary.json", [dict(reports=reports, effects=effects)])
    for name, report in reports.items():
        print(f"{name}: {report['correct']}/{report['n']} correct, {report['false_use']} false use")


if __name__ == "__main__":
    main()
