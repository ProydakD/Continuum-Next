"""Книга наблюдений CN Next 01. Только чтение локальных квитанций, без клиента API."""
from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from .cn_scoring import PLAN_SHA256, _lines, _parse


def digest(path: Path):
    return sha256(path.read_bytes()).hexdigest()


def encode(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def checksum(record):
    return sha256(encode(record)).hexdigest()


def load(path):
    return _parse(path.read_bytes())


def require(valid, message):
    if not valid:
        raise ValueError(message)


def index(path, key):
    rows = list(_lines(path.read_bytes(), str(path)))
    lookup = {row[key]: row for row in rows}
    require(len(lookup) == len(rows), f"duplicate {key}")
    return lookup


def charge(response, rates):
    counts = [response[field] for field in ("tokens_in", "tokens_out", "cached", "cache_write")]
    require(all(type(n) is int and n >= 0 for n in counts), "invalid usage counts")
    inp, out, cached, written = counts
    require(cached + written <= inp, "invalid cache")
    weights = (inp - cached - written, out, cached, written)
    units = sum(n * Decimal(str(rates[key])) for n, key in
                zip(weights, ("input", "output", "cached", "write"), strict=True))
    amount = units / 1_000_000
    require(abs(amount - Decimal(str(response["usd"]))) < Decimal("1e-14"), "tariff mismatch")
    return float(amount)


def _attach(root, result, batch, assignment, answer, r2, transfer):
    if batch == "E2":
        require(assignment in {f"e2-{i:03}" for i in range(1, 7)}, "unknown E2 slot")
        measurement = load(root / "e2/live" / (assignment + ".json"))
        require(measurement["response"] == answer and measurement["assignment"] == assignment,
                "different E2 receipt")
        result["observed"] = {row["variant"]: {k: row["comparison"][k] for k in ("tp", "fp", "fn")}
                              for row in measurement["rows"]}
        result["trial_status"] = measurement["status"]
    elif batch == "R2":
        trial = r2.pop(assignment)
        require(trial["response_sha256"] == answer["response_sha256"], "R2 answer mismatch")
        require(trial["tokens_in"] == answer["tokens_in"] + trial["encoder_tokens"]
                and trial["tokens_out"] == answer["tokens_out"], "encoder double count or missing")
        result["observed"] = {k: trial[k] for k in ("arm", "step", "first", "filtered", "final", "reason")}
        result.update(trial_status=trial["status"], encoder_calls=trial["encoder_calls"],
                      encoder_tokens=trial["encoder_tokens"])
    else:
        trial = transfer.pop(int(assignment[-2:]))
        require(trial["before_filter"] == checksum(answer), "transfer receipt mismatch")
        result["observed"] = {k: trial[k] for k in ("case", "role", "correct", "picked", "applied",
                                                   "correct_filtered") if k in trial}
        result["trial_status"] = trial["status"]


def read_receipts(root):
    require(digest(root / "plan.json") == PLAN_SHA256, "plan mismatch")
    config = load(root / "reader/config.json")
    plan = load(root / "transfer/manifest.json")
    require(config["plan_sha256"] == plan["plan_sha256"] == PLAN_SHA256, "pilot mismatch")
    r2 = index(root / "f/r2-reader/trials.jsonl", "assignment")
    transfer = index(root / "transfer/trials.jsonl", "id")
    jobs = []
    pending = set((root / "reader").glob("result-*.json")) | set((root / "transfer").glob("*.result.json"))
    for source in (root / "reader").glob("request-*.json"):
        request = load(source)
        assignment = request["assignment"]
        batch = "E2" if assignment.startswith("e2-") else "R2"
        key = checksum(assignment)
        require(request["config"] == checksum(config) and source.name == f"request-{key}.json", "bad reservation")
        jobs.append((request["at"], assignment, batch, source, source.parent / f"result-{key}.json",
                     config["model"]))
    for source in (root / "transfer").glob("*.request.json"):
        request = load(source)
        slot = request["job"]
        require(type(slot) is int and 0 <= slot < len(plan["jobs"]), "unknown transfer slot")
        scene, role, model = plan["jobs"][slot]
        require(source.name == f"{slot:02}.request.json" and request["manifest"] == checksum(plan)
                and (request["case"], request["role"]) == (scene, role), "different transfer cohort")
        jobs.append((request["at"], f"transfer-{slot:02}", "E4", source,
                     source.parent / f"{slot:02}.result.json", model))
    require(len(jobs) == len({row[1] for row in jobs}) == 56, "missing or repeated API assignment")
    rows = []
    for order, (when, name, cohort, source, target, model) in enumerate(sorted(jobs), start=1):
        require(target in pending, f"unresolved request {name}")
        pending.remove(target)
        receipt = load(target)
        answer = receipt["response"]
        require(receipt["request"] == checksum(load(source)) and receipt["checksum"] == checksum(answer),
                f"invalid receipt {name}")
        require(answer["reported_model"] == model and answer["reported_effort"] == config["effort"],
                "different measured configuration")
        require(answer["tokens_in"] <= config["max_input"] and answer["tokens_out"] <= config["max_output"],
                "per-request token budget exceeded")
        rate = plan["prices_usd_1m"][model]
        if cohort != "E4":
            require(rate == config["prices"], "mixed prices")
        row = dict(order=order, at=when, assignment=name, cohort=cohort, reported_model=model,
                   reported_effort=answer["reported_effort"], api_status=answer["status"],
                   request=source.relative_to(root).as_posix(), receipt=target.relative_to(root).as_posix(),
                   receipt_sha256=digest(target), encoder_calls=0, encoder_tokens=0,
                   usd=charge(answer, rate))
        row.update({field: answer[field] for field in ("tokens_in", "tokens_out", "cached",
                                                       "cache_write", "wait_ms")})
        _attach(root, row, cohort, name, answer, r2, transfer)
        rows.append(row)
    require(not pending and not transfer and not r2, "unpaired records")
    require(Counter(row["cohort"] for row in rows) == {"E2": 6, "R2": 40, "E4": 10}, "wrong cohort size")
    return rows


def usage(rows):
    fields = ("tokens_in", "tokens_out", "cached", "cache_write", "encoder_tokens", "encoder_calls")
    totals = {name: sum(row[name] for row in rows) for name in fields}
    totals.update(api_calls=len(rows), usd=round(sum(row["usd"] for row in rows), 10),
                  wait_ms=round(sum(row["wait_ms"] for row in rows), 3),
                  tokens_all=totals["tokens_in"] + totals["tokens_out"] + totals["encoder_tokens"],
                  slots=len(rows) + totals["encoder_calls"],
                  transport_status=dict(Counter(row["api_status"] for row in rows)),
                  measurement_status=dict(Counter(row["trial_status"] for row in rows)))
    return totals


def account(root):
    rows = read_receipts(root)
    limits = load(root / "plan.json")["limits"]["paid_pilot"]
    billed = usage(rows)
    require(billed["slots"] == limits["calls"] and billed["tokens_all"] <= limits["max_tokens_total"]
            and billed["usd"] <= limits["max_usd"], "frozen budget mismatch")
    cohorts = {key: usage([r for r in rows if r["cohort"] == key]) for key in ("E2", "R2", "E4")}
    models = {key: usage([r for r in rows if r["reported_model"] == key])
              for key in sorted({r["reported_model"] for r in rows})}
    local = {}
    for folder in ("f/r2-shared", "f/r2-pinned-shared", "f/r2-raw", "candidate02/r2-shared", "candidate02/r2-raw"):
        items = list(index(root / folder / "trials.jsonl", "assignment").values())
        local[folder] = dict(assignments=len(items), encoder_calls=sum(r["encoder_calls"] for r in items),
                             encoder_tokens=sum(r["encoder_tokens"] for r in items))
    raw = b"".join(encode(row) + b"\n" for row in rows)
    costs = dict(schema="cn.costs/1", plan_sha256=PLAN_SHA256, trials_sha256=sha256(raw).hexdigest(),
                 status="closed", remaining_calls=0, unresolved=0, paid_pilot=billed,
                 by_cohort=cohorts, by_api_model=models, limits=limits,
                 separate_local_r2=local, developers_usd=None, human_minutes=None,
                 scope="Synthetic API pilot only. Encoder slots in R2 are already included once. "
                       "Separate offline R2 reruns are not billable or part of these slots. "
                       "The per-series ledgers own other local costs. Unknown telemetry is not zero.",
                 valuation="Usage receipts times rates, not an invoice. API waiting only, not wall time.",
                 source=load(root / "reader/config.json")["price_source"], prices="transfer/manifest.json")
    return raw, costs
