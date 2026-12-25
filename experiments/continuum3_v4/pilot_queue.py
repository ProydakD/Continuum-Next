"""Строго последовательная очередь. Сначала устойчивый резерв, потом одна попытка."""

import json
import math
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .pilot_forms import canonical, require
from .pilot_plan import digest, price, read_plan, sha

_RECEIPT = {"response_id", "model", "effort", "status", "output_text", "input_tokens",
            "cached_tokens", "output_tokens", "reasoning_tokens"}
_HTTP = {401, 403, 429}


class Rejected(Exception):
    """Транспорт удостоверил неоплаченный HTTP-отказ. Не использовать для таймаута."""

    def __init__(self, http_status):
        require(type(http_status) is int and http_status in _HTTP, "unconfirmed rejection")
        self.http_status = http_status
        super().__init__(http_status)


def _db(work, mode):
    uri = (work / "queue.sqlite3").resolve().as_uri() + "?mode=" + mode
    return closing(sqlite3.connect(uri, uri=True, timeout=5.0))


def initialize(work, plan):
    with _db(work, "rwc") as db:
        db.execute("CREATE TABLE anchor (plan_sha256 TEXT PRIMARY KEY, head TEXT NOT NULL)")
        db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, payload BLOB NOT NULL, "
                   "sha256 TEXT UNIQUE NOT NULL)")
        with db:
            db.execute("INSERT INTO anchor VALUES (?, ?)", (plan["plan_sha256"],) * 2)


def _append(work, previous, payload):
    event = payload | {"previous": previous}
    head = digest(event)
    with _db(work, "rw") as db:
        db.execute("PRAGMA synchronous=FULL")
        with db:
            # Вторая копия процесса с устаревшим курсором не получит права на отправку.
            changed = db.execute("UPDATE anchor SET head=? WHERE head=?", (head, previous))
            require(changed.rowcount == 1, "concurrent queue update")
            db.execute("INSERT INTO events(payload,sha256) VALUES (?,?)", (canonical(event), head))
    return head


def _history(work, plan):
    head = plan["plan_sha256"]
    with _db(work, "ro") as db:
        db.execute("BEGIN")
        anchor = db.execute("SELECT plan_sha256,head FROM anchor").fetchall()
        events = []
        for i, (seq, raw, recorded) in enumerate(
            db.execute("SELECT id,payload,sha256 FROM events ORDER BY id"), start=1,
        ):
            event = json.loads(raw)
            require(i == seq and event["previous"] == head and raw == canonical(event)
                    and sha(raw) == recorded, "damaged queue")
            head = recorded
            events.append(event)
    require(anchor == [(plan["plan_sha256"], head)], "wrong queue or missing event")
    return head, events


def _check_limits(plan, limits):
    estimate = plan["estimate"]
    require(set(limits) == set(estimate), "required limits not specified")
    for k, amount in estimate.items():
        value = limits[k]
        require((type(value) is int or (type(value) is float and k == "usd"))
                and math.isfinite(value) and value >= amount, f"insufficient limit: {k}")


def _validate_receipt(receipt):
    require(isinstance(receipt, dict) and set(receipt) == _RECEIPT, "incomplete receipt")
    for k in ("response_id", "model", "effort", "status"):
        require(isinstance(receipt[k], str) and 0 < len(receipt[k]) <= 256, "bad receipt field")
    for k in ("input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens"):
        require(type(receipt[k]) is int and receipt[k] >= 0, "unknown usage")
    require(receipt["cached_tokens"] <= receipt["input_tokens"]
            and receipt["reasoning_tokens"] <= receipt["output_tokens"], "invalid token detail")
    require(receipt["output_text"] is None or isinstance(receipt["output_text"], str),
            "bad output_text")
    canonical(receipt)


def _reservation(slot, limits):
    return {"type": "RESERVE", "slot_id": slot["slot_id"], "sha256": slot["sha256"],
            "input_cap": slot["input_cap"], "limits": limits}


def _resume(work, plan):
    head, events = _history(work, plan)
    slots, config = plan["slots"], plan["config"]
    limits = events[0]["limits"] if events else None
    if events:
        _check_limits(plan, limits)
    receipts, seen = {}, set()
    attempts = inputs = outputs = cached = reasoning = elapsed = 0
    state, http = "READY", None
    for idx in range(0, len(events), 2):
        require(state in {"READY", "PARTIAL"} and attempts < len(slots),
                "attempt after queue stop")
        slot = slots[attempts]
        slot_id = slot["slot_id"]
        event = events[idx]
        require(event == _reservation(slot, limits) | {"previous": event["previous"]},
                "slot, order or limits changed")
        attempts += 1
        if idx + 1 == len(events):
            state = "UNKNOWN"
            break
        outcome = events[idx + 1]
        require(outcome["slot_id"] == slot_id and type(outcome["elapsed_ns"]) is int
                and outcome["elapsed_ns"] >= 0, "unexpected outcome")
        elapsed += outcome["elapsed_ns"]
        if outcome["type"] == "REJECTED":
            http = outcome["http_status"]
            require(http in _HTTP, "unconfirmed rejection")
            state = "REJECTED"
        elif outcome["type"] == "UNKNOWN":
            state = "UNKNOWN"
        else:
            require(outcome["type"] == "RECEIPT", "unexpected event")
            receipt = outcome["receipt"]
            _validate_receipt(receipt)
            receipts[slot_id] = outcome
            inputs += receipt["input_tokens"]
            outputs += receipt["output_tokens"]
            cached += receipt["cached_tokens"]
            reasoning += receipt["reasoning_tokens"]
            state = "PARTIAL" if attempts < len(slots) else "COMPLETE"
            if receipt["response_id"] in seen:
                state = "DUPLICATE"
            elif (receipt["model"] != config["model"]
                  or receipt["effort"] not in (config["effort"], "unknown")):
                state = "MISMATCH"
            elif (receipt["input_tokens"] > slot["input_cap"]
                  or receipt["output_tokens"] > config["max_output_tokens"]
                  or outcome["elapsed_ns"] > config["timeout_seconds"] * 10**9):
                state = "LIMIT"
            seen.add(receipt["response_id"])
    usd = price(config, inputs, outputs, cached)
    summary = {
        "state": state, "plan_sha256": plan["plan_sha256"], "transport": config["transport"],
        "attempts": attempts, "received": len(receipts), "pending": len(slots) - attempts,
        "input_tokens": inputs, "output_tokens": outputs, "cached_tokens": cached,
        "reasoning_tokens": reasoning, "seconds": elapsed / 10**9, "usd": float(usd),
        "unknown_charge": state == "UNKNOWN", "http_status": http,
        "limits": limits, "head": head,
    }
    return summary, receipts


def status(work: Path):
    return _resume(work, read_plan(work))[0]


def _attempt(work, head, slot, body, config, send):
    start = time.perf_counter_ns()
    try:
        receipt = send(body, slot["slot_id"], float(config["timeout_seconds"]))
        _validate_receipt(receipt)
        outcome = {"type": "RECEIPT", "receipt": receipt}
    except Rejected as exc:
        outcome = {"type": "REJECTED", "http_status": exc.http_status}
    except Exception:
        # Никогда не сериализуем текст ошибки транспорта. При KeyboardInterrupt
        # сохранённый незакрытый резерв также делает очередь UNKNOWN.
        outcome = {"type": "UNKNOWN"}
    outcome.update(slot_id=slot["slot_id"], elapsed_ns=time.perf_counter_ns() - start)
    _append(work, head, outcome)


def dispatch(work: Path, plan_sha256: str, limits: dict, send, *, cancel=lambda: False, take=None):
    require(isinstance(plan_sha256, str) and callable(send), "pin the plan and transport")
    require(take is None or type(take) is int and take >= 0, "invalid take")
    plan = read_plan(work, plan_sha256)
    config = plan["config"]
    _check_limits(plan, limits)
    require(config["transport"] == "mock" or plan["tokenizer"]["encoding"] == "o200k_base",
            "API requires token audit")
    while True:
        summary, _ = _resume(work, plan)
        require(summary["limits"] in (None, limits), "limits changed on resume")
        if summary["state"] not in {"READY", "PARTIAL"} or take == 0 or cancel():
            return summary
        slot = plan["slots"][summary["attempts"]]
        body = (work / "requests" / (slot["sha256"] + ".json")).read_bytes()
        require(sha(body) == slot["sha256"]
                and (work / "plan.json").read_bytes() == canonical(plan), "input changed")
        head = _append(work, summary["head"], _reservation(slot, limits))
        _attempt(work, head, slot, body, config, send)
        if take is not None:
            take -= 1
