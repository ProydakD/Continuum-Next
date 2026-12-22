"""Дополнительные разрезы цены. Исходная совокупность и критерии не меняются."""
from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(BASE.parents[1]))
from experiments.continuum3_v3.codec import digest, file_hash, load, require, save, wire
from experiments.continuum3_v3.uncertainty import pair


def add(parts):
    out = Counter()
    for part in parts:
        out.update(part)
    return dict(out)


def ratio(num, denom):
    return num / denom if denom else None


def cost(node):
    return sum(node[k] for k in ("initial", "probes", "calibration", "restoration"))


def breakdown(rows):
    out = Counter()
    for row in rows:
        kind = row["kind"]
        meters = sum(map(cost, row["nodes"]))
        selectors = sum(cost(n) for n in row["nodes"] if "discovery" in n)
        revoked = meters if kind == "revoked" else 0
        require(not revoked or not selectors, "revocation in selector")
        out.update(meters=meters, selector=selectors, revoked=revoked, rest=meters-selectors-revoked,
                   solved=int(row["solved"]), refused=int(row["refusal"]), assigned=1)
        out["kind_" + kind] += meters
        out["solved_" + kind] += row["solved"]
    return out


def h_units(h, group, title):
    a, b = ("H24", "H0") if group == "shared" else ("plan", "none")
    rows = [r[group][arm] for r in h for arm in (a, b)]
    values = {a: rows[::2], b: rows[1::2]}
    prefix = [r["common"]["meters"] for r in h]
    matches = [r["paired"][a] if group == "shared" else r["own"][a]["paired"] for r in h]
    result = dict(pair=title, projects=len(h), coincident=dict(totals=add(matches),
        saving=pair([m["candidate"] for m in matches], [m["baseline"] for m in matches], savings=True)))
    if group == "shared":
        result.update(prefix=sum(prefix), prefix_by_project=prefix, additional_irrelevant=sum(
            r["irrelevant_meters"] for r in h), with_paid_prefix=pair(
            [x["meters"]+p for x, p in zip(values[a], prefix, strict=True)],
            [x["meters"]+p for x, p in zip(values[b], prefix, strict=True)], savings=True))
    for k in ("meters", "solved"):
        result[k] = pair(*[[x[k] if k == "meters" else x[k]/x["tasks"] for x in values[arm]]
                           for arm in (a, b)], savings=k == "meters")
    for arm in (a, b):
        result[arm] = add({k: unit[k] for k in ("meters", "tasks", "solved", "refusals", "errors",
                          "initial", "calibration", "restoration", "probes")} for unit in values[arm])
    return result


def split(name):
    root = BASE / name
    saved = load(root / "result.json")
    units = saved["units"]
    require(load(root / "pin.json")["plan"] == saved["pin"], "unregistered run")
    summary = saved["summary"]
    h = [u["history"] for u in units]
    data = {"sha256": file_hash(root / "result.json"), "projects": len(units),
            "stages": {}, "readers": {}, "trajectories": {}, "transitions": {}, "history": {}}
    for stage in ("reader", "history", "block"):
        data["stages"][stage] = add({k: u["metrics"][stage][k] for k in ("wall_ns", "bytes")}
                                     for u in units)
    for name in summary["readers"]:
        costs = [u["reader_cost"][name] for u in units]
        data["readers"][name] = add(dict({k: v for k, v in c.items() if k != "proof"}, **c["proof"])
                                     for c in costs)
    for key in units[0]["history_pairs"]:
        data["transitions"][key] = add(u["history_pairs"][key] for u in units)
    for key in units[0]["transitions"]:
        data["transitions"][key] = {limit: add(u["transitions"][key][limit] for u in units)
                                     for limit in ("1", "2")}
    for label, subset in [("all", h), ("three", [x for x in h if not x["transfer"]]),
                          ("four", [x for x in h if x["transfer"]])]:
        if not subset:
            continue
        data["history"][label] = {k: h_units(subset, k, label) for k in ("shared", "own")}
    for name in h[0]["own"]:
        rows = [x["own"][name] for x in h]
        cheaper = []
        for record, track in zip(h, rows, strict=True):
            flags = [x["meters"] < y["meters"] for x, y in zip(track["cumulative"],
                     record["own"]["none"]["cumulative"], strict=True)]
            cheaper.append(next((i for i, win in enumerate(flags, 1) if win), None))
        def hist(v):
            return dict(Counter("never" if i is None else str(i) for i in v))
        data["trajectories"][name] = dict(first_less=hist(cheaper),
            sustained=hist(t["meters_only_break_even"] for t in rows),
            sustained_at_parity=hist(t["break_even"] for t in rows),
            sustained_wall_at_parity=hist(t["wall_break_even"] for t in rows))
    peak, coverage, examples = Counter(), Counter(), []
    reader_seeds = Counter()
    for u in units:
        def read(stage):
            path = root / "records" / f"{stage}-{u['index']:02}.json.gz"
            require(file_hash(path) == u["metrics"][stage]["sha256"], "raw record changed")
            row = load(path)
            check = row.pop("checksum")
            require(digest(row) == check and row["pin"] == saved["pin"], "record seal")
            return row["data"]
        doc = read("reader")
        reader_seeds.update(meters=doc["seed_external"], seed_ns=doc["seed_ns"])
        block = read("block")
        coverage.update(block_records=len(block), reader_arms=len(doc["arms"]),
                        block_calls=sum(len(t["steps"]) for t in block))
        for t in block:
            v = t["assessment"]
            coverage.update(block_skips=int(v["service_skip"]), malformed_plans=int(not v["valid_plan"]),
                            block_meter_all_controls=sum(v["meters"].values()))
            for step in t["steps"]:
                peak["block"] = max(peak["block"], step["cost"]["allocated_bytes"])
        trace = read("history")
        rows = [(k, series) for k in ("own", "shared") for series in trace[k].values()]
        rows.append(("common", trace["common"]))
        for group, track in rows:
            coverage["h_questions"] += len(track)
            for record in track:
                for n in record["nodes"]:
                    coverage.update(h_meter_all_controls=cost(n), h_calls=len(n["steps"]),
                                    h_skips=int(n.get("assessment", {}).get("service_skip", False)))
                    for step in n["steps"]:
                        peak[group] = max(peak[group], step["cost"]["allocated_bytes"])
        coverage["h_unrelated_pairs_cost"] += 2*sum(map(len, trace["unrelated"]))
        parts = {k: breakdown(trace["shared"][k]) for k in ("H0", "H24")}
        for key, sums in parts.items():
            require(sums["meters"] == u["history"]["shared"][key]["meters"], "group price")
        examples.append(dict(index=u["index"], transfer=trace["transfer"], **parts))
    decomposition = {}
    for key, subset in [("all", examples), ("three", [x for x in examples if not x["transfer"]]),
                        ("four", [x for x in examples if x["transfer"]])]:
        if not subset:
            continue
        totals = {k: add(project[k] for project in subset) for k in ("H0", "H24")}
        diff = {k: totals["H0"][k]-totals["H24"][k] for k in totals["H0"]}
        require(diff["meters"] == diff["selector"] + diff["revoked"] + diff["rest"], "price identity")
        decomposition[key] = dict(**totals, saving_decomposition=diff,
            other_numeric_saving=pair([p["H24"]["rest"] for p in subset],
                                       [p["H0"]["rest"] for p in subset], savings=True))
    data.update(coverage=coverage, seeds=reader_seeds, measured_worker_peak=peak,
                decomposition=decomposition, by_project=examples)
    return data


def model():
    folder = BASE / "pilot"
    paid = load(folder / "audited.json")
    costs = {arm: Counter() for arm in ("R1", "R2")}
    for slot in load(folder / "slots.json"):
        stem = folder / "external" / f"slot-{slot['index']:02}"
        rec = load(stem.with_suffix(".receipt"))
        usage = rec["result"]
        score = load(stem.with_suffix(".json"))["assessment"]
        costs[slot["arm"]].update(assigned=1, solved=int(score["solved"]), duration_ns=rec["duration_ns"],
            input=usage["input_tokens"], output=usage["output_tokens"], cached=usage["cached_tokens"],
            bytes=len(wire(slot["request"]).encode()), errors=int(score["accepted_wrong"]),
            stale_action=int(score["accepted_stale"]), stale_attempt=int(score["stale_attempt"]),
            stopped=int(score["stopped_attempt"]), stale_refusal=int(score["stale_on_refusal"]))
    for c in costs.values():
        usd = (100*c["input"] - 90*c["cached"] + 500*c["output"])/10**9
        c.update(usd=usd, per_assigned=usd/c["assigned"], per_solved=ratio(usd, c["solved"]))
    require(abs(sum(c["usd"] for c in costs.values())-paid["observed_estimate"]["standard_usd"]) < 1e-10,
            "model price mismatch")
    return costs


def maintenance():
    raw = load(HERE / "revision-e2/acceptance.json.gz")["data"]
    rows = raw["json_updates"]["rows"]
    require(all(r["simple"] == r["store"] for r in rows), "projection differs")
    truncated = [(s["name"], name) for s in raw["graph"]["main"]["steps"]
                 for name, card in s["snapshot"]["nodes"].items() if "truncated" in card["reasons"]]
    return dict(events=len(rows), store_ns=sum(r["store_ns"] for r in rows), json_ns=sum(
        r["json_ns"] for r in rows), meters=sum(r["new_measurements"] for r in rows),
        json_bytes=rows[-1]["bytes"], sqlite_bytes=rows[-1]["sqlite_bytes"], truncated=truncated)


if __name__ == "__main__":
    name = sys.argv[1]
    require(name in ("open", "selection", "final"), "wrong split")
    result = dict(series=split(name), model=model(), update=maintenance())
    path = HERE / f"details-{name}.json"
    if not path.exists():
        save(path, result)
    require(wire(result) == wire(load(path)), "detail drift")
    print(wire(dict(name=name, file=file_hash(path), coverage=result["series"]["coverage"])))
