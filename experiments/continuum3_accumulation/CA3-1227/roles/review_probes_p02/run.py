"""Последовательная калибровка. Только явно запрошенный execute обращается к Docker."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from portable import (check_registry, derive, describe, encode, evaluate, label, parse_lines, primary_status,
                      require, schedule, sha, verify_receipt)
from p02_review import check_once, from_control, materials, problem


RECORDS = HERE / "observations.jsonl"


def observe(row, arm):
    """Ровно один вызов API; отчёт primary содержит собственную штатную тройку."""
    try:
        controls = materials(row)
        changes = from_control(arm, row, controls)
        if arm == "P":
            p, item, _, _ = controls
            response = p.judge(item["key"], changes)
            marks = dict(success=response["success"], reason=response["reason"],
                         results=response["evidence"].get("results", []))
            return marks, primary_status(marks)
        raw = check_once(row, controls, changes)
        return raw, evaluate(row["cases"], raw)["status"]
    except Exception:
        if arm == "P":
            return dict(success=0, reason="technical", results=[]), "technical"
        return problem(), "technical"


def finish(reg, reg_hash):
    raw = RECORDS.read_bytes()
    receipts = parse_lines(raw)
    mask = derive(reg, reg_hash, receipts, sha(raw))
    summary = describe(reg, mask)
    for file, value in (("mask.json", mask), ("summary.json", summary)):
        path = HERE / file
        content = encode(value) + b"\n"
        if path.exists():
            require(path.read_bytes() == content, "existing output mismatch")
        else:
            with path.open("xb") as f:
                f.write(content)
        print(file, sha(content))
    print("receipts:", len(receipts), "selected:", summary["selected"], "excluded:", summary["excluded"])


def execute(reg_hash, reg):
    require(not (HERE / "mask.json").exists(), "batch already closed")
    for row in reg["rows"]:
        controls = materials(row)
        for arm in ("S", "R", "A", "M"):
            from_control(arm, row, controls)
    old = parse_lines(RECORDS.read_bytes()) if RECORDS.exists() else []
    tasks = list(schedule(reg["rows"]))
    require(len(old) <= len(tasks), "extra receipts")
    for item, (row, arm, n) in zip(old, tasks):
        verify_receipt(item, label(reg_hash, row, arm, n), row)
    with RECORDS.open("ab") as connection:
        for i, (row, arm, n) in enumerate(tasks[len(old):], len(old) + 1):
            request = label(reg_hash, row, arm, n)
            start = datetime.now(timezone.utc).isoformat()
            clock = perf_counter()
            raw, status = observe(row, arm)
            receipt = dict(input=request, utc=start, ms=round((perf_counter() - clock) * 1000),
                           raw=raw, status=status)
            verify_receipt(receipt, request, row)
            connection.write(encode(receipt) + b"\n")
            connection.flush()
            os.fsync(connection.fileno())
            if i % 10 == 0 or status in ("technical", "review"):
                print(i, "/", len(tasks), start, status, flush=True)
    finish(reg, reg_hash)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("execute", "finish"))
    parser.add_argument("--register", required=True)
    args = parser.parse_args()
    raw = (HERE / "REGISTER.json").read_bytes()
    require(args.register == sha(raw), "register commitment")
    reg = json.loads(raw)
    check_registry(reg)
    if args.action == "execute":
        execute(args.register, reg)
    else:
        finish(reg, args.register)


if __name__ == "__main__":
    main()
