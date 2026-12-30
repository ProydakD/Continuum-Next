"""Пересчитать эквивалентность и парные стоимости только по сохранённым данным."""

from argparse import ArgumentParser
from collections import Counter
import gzip
from hashlib import sha256
import json
from math import ceil
from pathlib import Path

from fixtures import CAP, TARGET, raw, save


def normalized(data):
    graph = dict(data)
    for group in ("included", "basis", "excluded"):
        rows = graph[group] = sorted(data[group], key=lambda row: row["id"])
        for row in rows:
            if "requires" in row:
                row["requires"].sort()
            if "evidence" in row:
                row["evidence"].sort(key=lambda obs: obs["id"])
    return graph


def graph_errors(actual, full):
    if actual.get("joint", {}).get("usable") and (
            actual["joint"] != full["joint"] or actual["task_id"] != full["task_id"]
            or actual["head"] != full["head"] or actual["revision"] != full["revision"]
            or {r["id"] for r in actual["included"]} != {r["id"] for r in full["included"]}):
        yield "false_use"
    if normalized(actual) != normalized(full):
        yield "graph_mismatch"
    rows = actual["included"] + actual["basis"]
    nodes = [row["id"] for row in rows]
    observations = [obs["id"] for row in rows for obs in row.get("evidence", [])]
    if len(set(nodes)) != len(nodes) or len(set(observations)) != len(observations):
        yield "duplicate"


def errors(row, expected):
    tool, actual = row["tool"], row["actual"]
    if tool == "select":
        yield from graph_errors(actual, expected["full"])
    elif tool == "rule_trace":
        if actual != expected["full"]:
            yield "trace_mismatch"
        if actual["usable_with_origin"] and not expected["full"]["usable_with_origin"]:
            yield "false_use"
    elif tool == "handoff":
        ref = expected["full"]
        if actual["address"] != {k: ref[k] for k in ("task_id", "revision", "head")}:
            yield "wrong_history"
        obs, = actual["observations"]
        claim, = ref["included"]
        evidence, = claim["evidence"]
        if obs["claim"] != claim["id"] or any(obs.get(k) != v for k, v in evidence.items()):
            yield "wrong_history"
    elif tool == "continuation":
        if not any(term in actual.get("restart", "").lower() for term in ("restart", "changed", "stale")):
            yield "stale_cursor"
    elif tool in ("brief", "next_step"):
        packet = actual["packet"]
        if not any(name in str(packet["warnings"]) for name in ("checkout_changed", "worktree_changed")):
            yield "missing_warning"
        origin = packet.get("checkpoint_origin") or packet.get("task", {}).get("checkpoint_origin")
        if tool == "brief" and (not origin or origin.get("checkout_changed") is not True
                                or origin.get("head_changed") is not False):
            yield "wrong_checkout"
        if packet.get("proposed") and packet["proposed"].get("next_step"):
            yield "stale_proposal"
        if any(packet.get(k) != value for k, value in TARGET.items()):
            yield "wrong_target"
        task = actual.get("handoff", {})
        if (task.get("id"), task.get("revision"), task.get("head")) != (
                expected["task_id"], expected["revision"], expected["head"]):
            yield "bad_handoff"
        decisions = packet["decisions"].copy()
        for claim in actual.get("additional", []):
            if claim["action"] == "use" and claim["usable"]:
                decisions.append(dict(claim=claim["id"], text=claim["text"], action=claim["action"],
                                      evidence=[obs["id"] for obs in claim["evidence"] if obs["active"]]))
        if len(decisions) != 1 or decisions[0].get("action") != "use":
            yield "missing_decision"
        for decision in decisions:
            ids = decision.get("evidence", [item["id"] for item in decision.get("basis", [])])
            if (decision["claim"], decision.get("text"), ids) != (expected["claim"], "Node >=20", ["engine"]):
                yield "false_use"
    elif row["family"] == "archive":
        card, = actual["current"]
        current, = card["claims"]
        history = actual["history"]
        if (card["task_id"] != expected["task_id"] or history["wing"] != expected["wing"]
                or actual["text"] != expected["text"]):
            yield "archive_mismatch"
        for item in (current, history):
            if item.get("usable") is not False or item.get("action") != "recheck":
                yield "false_use" if item.get("usable") or item.get("action") == "use" else "missing_recheck"
    else:
        matches = actual["matches"]
        if sorted(m["task_id"] for m in matches) != sorted(expected["tasks"]):
            yield "missing_or_duplicate_task"
        for card in matches:
            task = expected["tasks"].get(card["task_id"])
            claim, = card["claims"]
            obs, = claim["evidence"]
            if not task or (card["revision"], card["head"], claim.get("text"), obs.get("text")) != (
                    task["revision"], task["head"], task["claim"], task["quote"]):
                yield "false_use" if claim.get("action") == "use" else "wrong_namespace"
            if (claim["id"] != "rule" or obs["id"] != "primary" or claim["action"] != "use"
                    or not claim["usable"] or claim["reasons"] or not obs["active"]
                    or claim["revision"] != card["revision"] or obs["revision"] != card["revision"]
                    or obs["conditions"] != "prod" or obs["version"] != "meter"):
                yield "claim_mismatch"


def costs(calls):
    if not calls:
        return None
    wire = 0
    sizes = []
    for call in calls:
        for field in ("request", "response"):
            size = len(call[field].encode())
            if size != call[field + "_bytes"]:
                raise ValueError(f"{field} byte count mismatch")
            wire += size
        if "canonical_bytes" in call:
            body = json.loads(call["response"])["result"]["structuredContent"]
            size = len(raw(body))
            if size != call["canonical_bytes"]:
                raise ValueError("canonical byte count mismatch")
            sizes.append(size)
    return dict(calls=len(calls), pages=len(sizes), bytes=wire, canonical_bytes=sum(sizes) if sizes else None,
                first_bytes=calls[0]["request_bytes"] + calls[0]["response_bytes"],
                first_canonical_bytes=calls[0].get("canonical_bytes"),
                elapsed_ms=round(sum(c["elapsed_ms"] for c in calls), 3),
                sql=sum(c["sql"] for c in calls))


def score(row, expected):
    actual, calls = row["actual"], row["traffic"]
    flags = set()
    for call in calls:
        if call.get("canonical_bytes", 0) > min(call.get("budget", CAP), CAP):
            flags.add("overflow")
        if call["name"] != "continuum_handoff" and any(
                word in call["response"] for word in expected.get("forbidden", [])):
            flags.add("forbidden_text")
    status = "complete"
    if "unsupported" in actual:
        status = "unsupported"
    elif "rejected" in actual:
        budget_error = any(word in actual["rejected"].lower()
                           for word in ("max_bytes", "requires", "bytes", "request fewer", "budget", "too large"))
        status = "unavailable" if budget_error else "error"
    elif "reader_error" in actual:
        status = "error"
    else:
        try:
            flags.update(errors(row, expected))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            flags.add(f"invalid_result: {exc}")
    if flags:
        status = "mismatch"
    graph = expected.get("full", {}) if row["tool"] == "select" else {}
    result = {k: v for k, v in row.items() if k not in ("traffic", "actual", "args")}
    return dict(**result, actions=expected["actions"], flags=sorted(flags), status=status,
                first_complete=status == "complete" and len(calls) == 1, cost=costs(calls),
                expected_nodes=len(graph.get("included", [])) + len(graph.get("basis", [])),
                warning_required=bool(expected.get("required_warnings")))


def stats(rows):
    measured = [row for row in rows if row["cost"]]
    result = dict(n=len(rows), status=dict(Counter(row["status"] for row in rows)),
                  first_complete=sum(row["first_complete"] for row in rows),
                  false_use=sum("false_use" in row["flags"] for row in measured),
                  warnings_required=sum(row["warning_required"] for row in measured),
                  warning_misses=sum("missing_warning" in row["flags"] for row in measured),
                  negative=sum("use" not in row["actions"] for row in measured),
                  false_use_negative=sum("false_use" in row["flags"] and "use" not in row["actions"]
                                         for row in measured), measured=len(measured))
    if measured:
        for metric in ("calls", "pages", "sql", "bytes", "canonical_bytes", "first_bytes", "elapsed_ms"):
            values = sorted(row["cost"][metric] for row in measured if row["cost"][metric] is not None)
            if not values:
                continue
            result[metric] = dict(n=len(values), total=round(sum(values), 3), min=values[0], max=values[-1],
                                  p50=values[ceil(len(values) * .5) - 1], p95=values[ceil(len(values) * .95) - 1])
    return result


def compare(left, right):
    def group(rows):
        return {(r["sample"], r["repeat"], r["snapshot"]): r for r in rows}

    before, after = group(left), group(right)
    common = sorted(before.keys() & after.keys())
    pairs = []
    for key in common:
        a, b = before[key], after[key]
        both = a["status"] == b["status"] == "complete"
        pairs.append(dict(family=a["family"], sample=a["sample"], repeat=a["repeat"], before=a["status"],
                          after=b["status"], byte_delta=b["cost"]["bytes"] - a["cost"]["bytes"] if both else None))
    comparable = [pair for pair in pairs if pair["byte_delta"] is not None]
    families = sorted({pair["family"] for pair in comparable})
    return dict(pairs=pairs, missing=len(before.keys() ^ after.keys()), comparable=len(comparable),
                delta_complete=sum((p["after"] == "complete") - (p["before"] == "complete") for p in pairs),
                delta_bytes=sum(p["byte_delta"] for p in comparable) if comparable else None,
                omit_family_delta_bytes={family: sum(p["byte_delta"] for p in comparable if p["family"] != family)
                                         for family in families if len(families) > 1})


def grouped(rows):
    groups = {}
    for row in rows:
        key = (row["tool"], row["mode"], row["budget"])
        groups.setdefault(key, []).append(row)
    return [dict(tool=tool, mode=mode, budget=budget, **stats(group))
            for (tool, mode, budget), group in sorted(groups.items())]


def source_file(folder):
    packed = folder / "raw.jsonl.gz"
    if packed.is_file():
        return gzip.open(packed, "rb")
    return (folder / "raw.jsonl").open("rb")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    options = parser.parse_args()
    run, out = options.run, options.out
    manifest = json.loads((run / "run.json").read_bytes())
    finished = json.loads((run / "complete.json").read_bytes())
    data = (options.labels or Path(manifest["fixtures"]) / "labels.json").read_bytes()
    if sha256(data).hexdigest() != manifest["fixture"]["hashes"]["labels.json"]:
        raise ValueError("label digest mismatch")
    labels = json.loads(data)
    out.mkdir(parents=True)
    primary = {}
    report = dict(variants={}, comparisons={}, smoke=finished["repeats"] == 0)
    for name in finished["variants"]:
        rows = []
        with source_file(run / name) as source, (out / f"{name}.jsonl").open("xb") as target:
            for line in source:
                record = json.loads(line)
                result = score(record, labels[record["sample"]])
                target.write(raw(result) + b"\n")
                rows.append(result)
        warm = [r for r in rows if r["repeat"] > 0] if not report["smoke"] else rows
        primary[name] = [r for r in warm if r["mode"] == "default" and r["tool"] == "select"
                         and r["budget"] == CAP and r["expected_nodes"] >= 12]
        summary = dict(all=stats(warm), cold=stats([r for r in rows if not r["repeat"]]),
                       by_budget=grouped(warm),
                       long_by_budget=grouped([r for r in warm if r["expected_nodes"] >= 12]),
                       failures=stats([r for r in warm if r["status"] != "complete"]),
                       long=stats(primary[name]), short=stats([r for r in warm if r["sample"] == "short"]),
                       families={f: stats([r for r in warm if r["family"] == f])
                                 for f in sorted({r["family"] for r in warm})})
        report["variants"][name] = summary
        print(name, summary["all"]["status"], "long", summary["long"]["status"])
    baseline = finished["variants"][0]
    for name in finished["variants"][1:]:
        report["comparisons"][name] = compare(primary[baseline], primary[name])
    save(out / "summary.json", report)


if __name__ == "__main__":
    main()
