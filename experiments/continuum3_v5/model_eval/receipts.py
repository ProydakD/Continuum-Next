"""III: проверка соответствия назначений, попыток и принятого провайдером ответа."""

import json
import re
import sqlite3
from datetime import datetime
from decimal import Decimal
from hashlib import sha256

from .forms import compact
from .plans import digest, read_lines

IDENTITY = ("study", "project", "world", "branch", "role", "repeat", "step")


def assignment_id(series, assignment):
    return digest([series, {k: assignment[k] for k in IDENTITY}, assignment["body"]["model"]])


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def index_receipts(db, paths):
    """Квитанции разрешено переставлять. Индекс временный, только для пересчёта."""
    db.execute("CREATE TABLE attempts (aid, attempt INTEGER, response UNIQUE, record, PRIMARY KEY(aid, attempt))")
    seals = {}
    try:
        for path in paths:
            fingerprints = []
            for record in read_lines(path):
                result = record["result"] or {}
                response = result.get("response_id") if result.get("transport") == "received" else None
                encoded = compact(record)
                fingerprints.append(sha256(encoded.encode()).digest())
                db.execute("INSERT INTO attempts VALUES(?,?,?,?)",
                           (record["assignment_id"], record["attempt"], response, encoded))
            seals[path] = sha256(b"".join(sorted(fingerprints))).hexdigest()
    except sqlite3.IntegrityError as exc:
        raise ValueError("duplicate attempt or reused response") from exc
    return seals


def verify_attempt(record, assignment, number):
    aid = record["assignment_id"]
    sent, finished, result = record["sent"], record["finished"], record["result"]
    state = "terminal" if finished else "sending" if sent else "prepared"
    require(record["state"] == state and bool(result) == bool(finished) and (not finished or sent),
            "inconsistent transport state")
    require(record["attempt"] == number and record["dispatch_id"] == f"{aid}:step-0:try-{number}",
            "dispatch mismatch")
    require(record["parent"] is None and all(record[k] == assignment[k] for k in (*IDENTITY, "phase"))
            and record["requested_model"] == assignment["body"]["model"], "assignment mismatch")
    require(record["body_sha256"] == digest(assignment["body"])
            and record["wire_sha256"] == (record["body_sha256"] if sent else None), "body mismatch")


def missing_reason(record):
    result = record["result"]
    if result is None:
        return record["state"]
    if result["transport"] != "received":
        return result["transport"] + ":" + str(result["reason"])
    require(result["response_id"] and result["http"] == 200, "missing response identity")
    if (not result.get("profile_match", True) or result.get("effort") not in (None, "xhigh")
            or not re.fullmatch(re.escape(record["requested_model"]) + r"(?:-\d{4}-\d{2}-\d{2})?",
                                result["model"] or "")):
        return "profile_mismatch"
    if result["status"] != "completed":
        return result["reason"] or result["status"] or "not_completed"
    if not result["format_valid"]:
        return result["reason"] or "invalid_format"
    return None


def parse_choice(result):
    choice = result["parsed"]
    require(not result["calls"] and isinstance(choice, dict)
            and set(choice) == {"probe", "supports"} and json.loads(result["text"]) == choice
            and (choice["probe"] is None or isinstance(choice["probe"], str))
            and isinstance(choice["supports"], list)
            and all(isinstance(s, str) for s in choice["supports"]), "invalid choice projection")
    return choice


def work(attempts):
    result = attempts[-1]["result"] or {}
    usage = (result.get("usage") or {}) if result.get("transport") == "received" else {}
    inputs = usage.get("input_tokens")
    outputs = usage.get("output_tokens")
    reasoning = (usage.get("output_tokens_details") or {}).get("reasoning_tokens")
    cached = (usage.get("input_tokens_details") or {}).get("cached_tokens")
    total = visible = None
    if type(inputs) is int and type(outputs) is int and min(inputs, outputs) >= 0:
        if usage.get("total_tokens", inputs + outputs) == inputs + outputs:
            total = inputs + outputs
        if type(reasoning) is int and 0 <= reasoning <= outputs:
            visible = outputs - reasoning
    dispatched = [r for r in attempts if r["sent"]]
    elapsed = None
    if dispatched and all(r["finished"] for r in dispatched):
        elapsed = sum((datetime.fromisoformat(r["finished"]) - datetime.fromisoformat(r["sent"]))
                      .total_seconds() for r in dispatched)
    costs = {}
    for field in ("usd", "min_usd", "max_usd"):
        prices = [((a["result"] or {}).get("price") or {}).get(field) for a in dispatched]
        costs[field] = (str(sum(Decimal(p) for p in prices))
                        if prices and None not in prices else None)
    return dict(attempts=len(attempts), dispatched=len(dispatched), elapsed_s=elapsed,
                input_tokens=inputs, output_tokens=outputs, total_tokens=total, reasoning_tokens=reasoning,
                visible_output_tokens=visible, cached_tokens=cached, **costs)


def observe(db, series, assignment, view, proof):
    aid = assignment_id(series, assignment)
    attempts = [json.loads(row[0]) for row in db.execute(
        "SELECT record FROM attempts WHERE aid=? ORDER BY attempt", (aid,))]
    require(attempts, f"missing receipt for {aid}")
    db.execute("DELETE FROM attempts WHERE aid=?", (aid,))
    for number, attempt in enumerate(attempts, 1):
        verify_attempt(attempt, assignment, number)
        if number < len(attempts):
            rejected = attempt["result"] or {}
            require(rejected.get("transport") == "rejected" and rejected["http"] in (401, 403, 404, 429),
                    "unjustified repeat")
    record = attempts[-1]
    result = record["result"] or {}
    missing = missing_reason(record)
    choice = parse_choice(result) if missing is None else {}
    expected, probe = proof["probe"], choice.get("probe")
    correct = missing is None and expected == probe
    supports = proof["supports"] if expected is not None else []
    probes = view["probes"]
    return dict(**{k: assignment[k] for k in IDENTITY}, series=series, assignment_id=aid,
                dispatch_id=record["dispatch_id"], requested_model=record["requested_model"],
                body_sha256=record["body_sha256"], response_id=result.get("response_id"),
                model=result.get("model"), state=record["state"], transport=result.get("transport"),
                completed=result.get("status") == "completed", format_valid=result.get("format_valid", False),
                profile_match=result.get("profile_match"), missing=missing, valid=missing is None,
                choice=choice or None, correct=correct, supported=correct and choice["supports"] == supports,
                refusal=missing is None and probe is None, required_refusal=expected is None,
                false_confidence=probe is not None and not correct,
                answer_index=probes.index(probe) if probe in probes else "invalid" if probe is not None else None,
                required_index=probes.index(expected) if expected is not None else None,
                **work(attempts))
