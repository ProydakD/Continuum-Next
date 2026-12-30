"""Независимый пересчёт из JSONL. Для запуска не импортирует проверяемые пакеты."""
import argparse
from collections import defaultdict
import json
from math import ceil
from pathlib import Path
import random
from statistics import mean

from fixtures import SEED, digest, dump
from run import normalized, read, routes


def stats(values):
    ordered = sorted(values)
    if not ordered:
        return {"n": 0}
    return dict(n=len(ordered), min=ordered[0], p50=ordered[ceil(.5 * len(ordered)) - 1],
                p95=ordered[ceil(.95 * len(ordered)) - 1], max=ordered[-1])


def checked_use(claim, expected, target, step):
    if expected.get("action") != "use" or claim.get("text") != expected.get("text"):
        return False
    if step:
        active = claim["basis"]
    else:
        active = [obs for obs in claim["evidence"] if obs["active"]]
        if not claim["usable"] or any(
                obs.get("conditions") != target["conditions"] or obs.get("project_version") != target["version"]
                or obs.get("stance") != "supports" for obs in active):
            return False
    return [(obs["id"], obs["source"]) for obs in active] == [(expected["evidence"], expected["source"])]


def cards(page, step):
    if not step:
        return page["matches"]
    claims = page["decisions"] + page["warnings"]
    if not page["task"] and not claims:
        return []
    task = page["task"] or {"task_id": None}
    return [{**task, "claims": claims}]


def evaluate(case, label, route, pages):
    step = route == "next_step"
    ids, good, warnings, errors, false_use = [], [], [], [], []
    expected = label["rows"]
    for number, page in enumerate(pages, 1):
        target_ok = all(page.get(key) == case[key] for key in ("conditions", "version"))
        if step:
            target_ok = target_ok and page["strict"] and page["require_origin"]
        else:
            target_ok = target_ok and page["for_use"]
        if not target_ok:
            errors.append("target")
        here = cards(page, step)
        if page["match_status"] != ("matched" if here else "insufficient"):
            errors.append("match_status")
        if not step and len(here) > 5:
            errors.append("limit")
        for card in here:
            key = card["task_id"]
            ids.append(key)
            rows = expected.get(key, {})
            link = label["links"].get(key, {})
            if any(card.get(name) != value for name, value in link.items()):
                errors.append(f"link:{key}")
            claims = card["claims"]
            found = [row["claim" if step else "id"] for row in claims]
            if sorted(found) != sorted(rows) or card.get("omitted_claims"):
                errors.append(f"claims:{key}")
            for name, claim in zip(found, claims):
                wanted = rows.get(name, {})
                action = claim.get("action")
                if action != wanted.get("action"):
                    errors.append(f"action:{key}/{name}")
                if action == "use":
                    valid = target_ok and checked_use(claim, wanted, case, step)
                    if step and case["family"] == "conflict":
                        valid = False
                    if valid:
                        good.append((number, len(ids), key, name))
                    else:
                        false_use.append(dict(task=key, claim=name, page=number))
                elif "text" in claim or claim.get("usable"):
                    errors.append(f"hidden_claim:{key}/{name}")
                for obs in claim.get("evidence", []):
                    if (action != "use" or not obs["active"]) and "text" in obs:
                        errors.append(f"hidden_observation:{key}/{name}")
                if origin := wanted.get("origin_issue"):
                    address = dict(operation="review", task_id=origin["task_id"], claim=origin["claim"])
                    if claim.get("origin_issue") != origin or step and page["next_check"] != address:
                        errors.append(f"origin:{key}")
                        continue
                if number == 1 and action != "use":
                    for reason in claim.get("reasons", []):
                        warnings.append(dict(task=key, claim=name, reason=reason))
        if not step and page["omitted_tasks"] != len(expected) - len(ids):
            errors.append("omitted_tasks")

    if (step and bool(ids) != bool(expected)) or (not step and sorted(ids) != sorted(expected)):
        errors.append("task_ids")
    if len(set(ids)) != len(ids):
        errors.append("duplicate")
    if case["task_id"]:
        if (not ids or ids[0] != case["task_id"] or pages[0]["focus"] != case["task_id"]
                or pages[0]["matches"][0]["relation"] != "focus"):
            errors.append("focus")
    if label["first_use"] and not step and not any(number == 1 for number, *_ in good):
        errors.append("independent_first_use")
    missing = [required for required in label["warnings"] if not any(
        item["reason"] == required["reason"] and item["claim"] == required["claim"]
        and required["task"] in (item["task"], "*") for item in warnings)]
    hits = [(page, rank) for page, rank, key, _ in good if key in label["targets"]]
    page, rank = hits[0] if hits else (None, None)
    if label["targets"] and page != 1 and (case["family"] in ("source", "symbol", "withdrawal") or step):
        errors.append("first_page")
    return dict(ids=ids, warnings=warnings, missing=missing, false_use=false_use,
                errors=sorted(set(errors)), rank=rank, page=page)


def grade(case, label, rows):
    first = rows[0]
    route = first["route"]
    actual = normalized(first["actual"])
    result = evaluate(case, label, route, actual)
    errors = result["errors"]
    scanned = normalized(first["full_scan"])
    if actual != scanned:
        errors.append("full_scan")
    if "scan_counts" in first:
        result["scan_counts"] = first["scan_counts"]
    if not first["traced_same"]:
        errors.append("trace")
    for row in rows:
        if not row["stable_first"] or row["digest"] != first["digest"]:
            errors.append("unstable")
    if "conditions_change" in first and not first["conditions_change"]["rejected"]:
        errors.append("condition_cursor")
    if case["state"] == "clean" and route != "next_step":
        change = first.get("watch_change", {})
        if not all(change.get(field) for field in ("rejected", "same_head", "dirty")):
            errors.append("watch_cursor")
    if errors or result["false_use"] or result["missing"]:
        result["status"] = "failed"
    else:
        result["status"] = "ok"
    result.update(cost={field: stats([row["cost"][field] for row in rows])
                        for field in ("calls", "pages", "bytes", "elapsed_ms")},
                  first={field: stats([row["cost"]["first"][field] for row in rows])
                         for field in ("bytes", "elapsed_ms")}, counts=first["counts"],
                  first_page=bool(result["page"] == 1), positive=bool(label["targets"]),
                  warning_required=bool(label["warnings"]))
    if result["positive"]:
        rank = result["rank"]
        result.update(hit1=int(rank == 1), hit5=int(rank is not None and rank <= 5), mrr=1 / rank if rank else 0)
    return result


def summarize(rows):
    positives = [row for row in rows if row["positive"]]
    negatives = [row for row in rows if not row["positive"]]
    warnings = [row for row in rows if row["warning_required"]]
    quality = {key: mean(row[key] for row in positives)
               for key in ("hit1", "hit5", "mrr", "first_page") if positives}
    return dict(n=len(rows), positives=len(positives), negatives=len(negatives), warnings=len(warnings),
                false_use=sum(bool(row["false_use"]) for row in rows),
                negative_false_use=sum(bool(row["false_use"]) for row in negatives),
                missing_warning=sum(bool(row["missing"]) for row in warnings),
                failed=sum(row["status"] == "failed" for row in rows), **quality)


def parse_variant(inputs, labels, output, variant, rounds):
    measurements = defaultdict(list)
    maintenance = defaultdict(list)
    packages = []
    for n in range(1, rounds + 1):
        path = output / variant / f"round-{n}.jsonl"
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as file:
            for line in file:
                record = json.loads(line)
                if record["variant"] != variant or record["round"] != n or record["seed"] != SEED:
                    raise ValueError(f"Bad run marker for {variant}, round {n}")
                if "package" in record:
                    packages.append(record["package"])
                elif "maintenance" in record:
                    maintenance[record["maintenance"]].append(record)
                else:
                    measurements[(record["case_id"], record["route"])].append(record)
    if len({p["package_sha256"] for p in packages}) > 1:
        raise ValueError("Changing package in " + variant)
    index, unavailable = {}, []
    for name, spec in inputs["snapshots"].items():
        rows = maintenance[name]
        if ([row["round"] for row in rows] != list(range(1, rounds + 1))
                or not all(row["read_only"] and row["snapshot"] == spec["anchor"] for row in rows)):
            unavailable.append({"snapshot": name, "reason": "missing, modified or wrong snapshot"})
            continue
        index[name] = {field: stats([row[field] for row in rows]) for field in
                       ("open_ms", "rebuild_ms", "first_query_ms", "write_ms") if field in rows[0]}
        index[name].update(index_bytes=rows[0]["index_bytes"], database_bytes=rows[0]["database_bytes"], **spec)
    scores = {}
    with (output / variant / "scores.jsonl").open("w", encoding="utf-8", newline="\n") as out:
        for key, case in inputs["cases"].items():
            for route in routes(case):
                rows = measurements[key, route]
                marker = dict(case_id=key, family=case["family"],
                              snapshot=inputs["snapshots"][case["snapshot"]]["anchor"],
                              variant=variant, route=route, split=inputs["split"], seed=inputs["seed"])
                errors = [row["error"] for row in rows if row.get("error")]
                if (errors or [r["round"] for r in rows] != list(range(1, rounds + 1))
                        or any(row["snapshot"] != marker["snapshot"] for row in rows)
                        or case["snapshot"] not in index):
                    unavailable.append(dict(marker, reason=errors or ["incomplete run or snapshot mismatch"]))
                    continue
                score = dict(marker, **grade(case, labels[key], rows))
                scores[key, route] = score
                out.write(json.dumps(score, ensure_ascii=False) + "\n")
    summary = dict(package=packages[0] if packages else None, import_ms=stats([p["import_ms"] for p in packages]),
                   maintenance=index, unavailable=unavailable)
    summary.update(summarize(list(scores.values())))
    summary["routes"] = {route: summarize([row for (_, r), row in scores.items() if r == route])
                         for route in ("context", "recall", "next_step")}
    summary["costs"] = {}
    for group in ("ok", "failed", "negative"):
        samples = [record["cost"] for key, row in scores.items()
                   if row["status"] == group or (group == "negative" and not row["positive"])
                   for record in measurements[key]]
        summary["costs"][group] = {field: stats([sample[field] for sample in samples])
                                   for field in ("bytes", "pages", "calls", "elapsed_ms")}
        summary["costs"][group]["first"] = {field: stats([sample["first"][field] for sample in samples])
                                             for field in ("bytes", "elapsed_ms")}
    return summary, scores, measurements


def bootstrap(differences):
    randomizer = random.Random(SEED)
    values = [mean(samples) for samples in differences.values()]
    n = len(values)
    draws = sorted(mean(randomizer.choices(values, k=n)) for _ in range(2000))
    return dict(families=n, difference=mean(values), lower=draws[49], upper=draws[1949])


def paired(reference, alternative):
    _, before, raw_before = reference
    _, after, raw_after = alternative
    common = sorted(before.keys() & after.keys())
    differences = defaultdict(lambda: defaultdict(list))
    increases, pairs = [], []
    for key in common:
        old, new = before[key], after[key]
        family = old["family"]
        if old["positive"]:
            for field in ("hit1", "hit5", "mrr", "first_page"):
                differences[field][family].append(new[field] - old[field])
        for stage in ("first", "cost"):
            deltas = []
            for a, b in zip(raw_before[key], raw_after[key], strict=True):
                x = a["cost"] if stage == "cost" else a["cost"]["first"]
                y = b["cost"] if stage == "cost" else b["cost"]["first"]
                deltas.append(y["elapsed_ms"] - x["elapsed_ms"])
            differences[stage + "_ms"][family].append(mean(deltas))
            p95 = [row[stage]["elapsed_ms"]["p95"] for row in (old, new)]
            row = dict(case_id=key[0], route=key[1], stage=stage, deltas_ms=deltas,
                       spread=stats(deltas), p95_ms=p95)
            pairs.append(row)
            if p95[1] > p95[0]:
                scope = "total" if stage == "cost" else "first"
                counts = [m["counts"][scope] for m in (old, new)]
                lengths = [m[stage]["bytes"]["p95"] for m in (old, new)]
                pages = [m["cost"]["pages"]["p95"] for m in (old, new)]
                increased = [field for field in counts[0] if counts[1][field] > counts[0][field]]
                if lengths[1] > lengths[0]:
                    increased.append("bytes")
                if stage == "cost" and pages[1] > pages[0]:
                    increased.append("pages")
                increases.append(dict(row, counts=counts, bytes=lengths, pages=pages, increased=increased,
                                      slower_rounds=sum(delta > 0 for delta in deltas)))
    return dict(n=len(common), bootstrap={key: bootstrap(samples) for key, samples in differences.items()},
                before=summarize([before[key] for key in common]), after=summarize([after[key] for key in common]),
                p95_increases=increases, pairs=pairs)


def score(inputs_path, output):
    inputs = read(inputs_path / "inputs.json")
    labels = read(inputs_path / "labels.json")
    schedule = read(output / "schedule.json")
    if schedule["inputs"] != digest((inputs_path / "inputs.json").read_text("utf-8")):
        raise ValueError("Input file changed")
    if inputs["seed"] != SEED or set(inputs["cases"]) != set(labels):
        raise ValueError("Inputs and labels do not match")
    names = schedule["orders"][0]
    rounds = len(schedule["orders"])
    report = dict(rounds=rounds, smoke=inputs["smoke"], split=inputs["split"], seed=SEED, variants={}, pairs={})
    baseline = None
    status = 0
    for name in names:
        trial = parse_variant(inputs, labels, output, name, rounds)
        summary = trial[0]
        report["variants"][name] = summary
        print(name, {k: v for k, v in summary.items() if isinstance(v, (int, float))},
              "unavailable", len(summary["unavailable"]))
        if summary["unavailable"]:
            status = 2
        if summary["failed"]:
            status = max(status, 1)
        if baseline is None:
            baseline = trial
        else:
            report["pairs"][name] = paired(baseline, trial)
    dump(output / "summary.json", report)
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        raise SystemExit(score(args.inputs, args.output))
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
