"""Поправка для конкретного закрытого журнала. Слот 00 невосполним, допустимы только 01–35."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from . import budget, metrics, reader, reader_access as access, reader_transport as transport, score
from .protocol import digest, encode, fingerprint, generate, load, require, save

ACCESS = "e59997ba1202797d8cce173f797bb3b32e9fad6e78934eb809020299628998fa"
SUFFIX = "460ff38431771a1ef5a7254fce8cb76b41944fc85dacaad2e176af819539f050"
LIMITS = dict(input_tokens=budget.INPUT, output_tokens=budget.OUTPUT, seconds=budget.SECONDS)


def inputs():
    parent, slots = access.original()
    root = access.FOLDER / "continuation"
    receipts = [f for f in root.iterdir() if f.name != "slots"]
    require(digest(fingerprint(receipts)) == ACCESS, "access receipts drift")
    booking = load(root / "project-access.reserve")
    receipt = load(root / "project-access.json")
    checksum = receipt.pop("checksum")
    require(digest(receipt) == checksum and receipt["reserve"] == digest(booking)
            and receipt["result"] == dict(model=budget.MODEL, status=200)
            and digest(slots[1:]) == booking["plan"]["remaining"] == SUFFIX, "wrong approved suffix")
    deadline = load(access.FOLDER / "live/start.json")["start"] + parent["max_wall_seconds"]
    plan = dict(parent=access.ORIGINAL, closed=access.CLOSED, metadata=ACCESS, suffix=SUFFIX,
                indices=[1, 35], skip=[0], unknown_usage=[0], reserved=budget.estimate(1),
                remaining=budget.estimate(35), total=parent["budget"]["reader"], deadline=deadline,
                method="descriptive only if all 12 C/E pairs and 11 changes; no imputation",
                guard="stop on any further failure, uncertainty, drift or overrun; never repeat",
                credential="project_process_only", code=fingerprint(
                    [Path(__file__), Path(transport.__file__), Path(access.__file__)]))
    require(plan["total"] == budget.estimate(len(slots)), "budget changed")
    return plan, parent, slots


def _assess(parent, slot, answer):
    world = generate(parent["worlds"][slot["world"]])
    packet = json.loads(slot["request"]["input"])
    return score.assess(world, packet["question"], packet["history"], answer)


def _summary(rows):
    # Исходный reader.summarize требует 12 троек. Нельзя дописывать отсутствующее чтение.
    arms = {}
    fields = ("action_ok", "pair_ok", "bindings_ok", "basis_ok", "next_ok",
              "protocol_ok", "goal_ok", "stale_use", "unjustified_refusal")
    for arm, n in (("C", 12), ("E", 12), ("changed", 11)):
        group = [r for r in rows if r["arm"] == arm]
        require([r["world"] for r in group] == list(range(12 - n, 12)), "incomplete arm")
        arms[arm] = dict(n=n, **{k: sum(r["assessment"][k] for r in group) for k in fields},
                         refusal=sum(r["result"]["answer"]["action"] == "RECHECK" for r in group))
    def contrast(field):
        return metrics.paired(*[[r["assessment"][field] for r in rows if r["arm"] == a] for a in ("C", "E")])
    return dict(by_arm=arms, paired_id=contrast("action_ok"), paired_grounded=contrast("goal_ok"))


def execute(command, *, live=False, approval=None, stop_after=None):
    plan, parent, slots = inputs()
    pin = digest(plan)
    if command == "plan":
        return dict(plan=plan, digest=pin)
    write = command in ("run", "resume")
    require(write or command in ("audit", "status"), "unknown operation")
    if write:
        require(live and approval == pin, "explicit approval of this amendment required")
        reader.preflight(slots)
    root = access.FOLDER / "continuation/slots"
    state = dict(amendment=pin, parent=plan["parent"], recorded=0, failed=[0],
                 unknown_usage=[0], pending=list(range(1, 36)), uncertain=[],
                 observed=dict(input_tokens=0, output_tokens=0, ns=0))
    if command == "status" and not root.exists():
        return state
    if command == "run":
        require(time.time() + budget.SECONDS <= plan["deadline"], "expired")
        root.mkdir(exist_ok=False)
        save(root / "start.json", dict(plan=plan, started=time.time()))
    start = load(root / "start.json")
    require(encode(start["plan"]) == encode(plan), "amendment drift")
    previous, when = digest(start), start["started"]
    require(load(root.parent / "project-access.reserve")["started"] <= when <= plan["deadline"], "invalid start")
    names = {"start.json"}
    rows, key = [], None
    for i, slot in enumerate(slots[1:], 1):
        path = root / f"slot-{i:02}.json"
        reserve = path.with_suffix(".reserve")
        record = dict(**slot, index=i, previous=previous, amendment=pin)
        allocation = dict(index=i, request=digest(record), **LIMITS)
        if not path.exists():
            if reserve.exists():
                require(command == "status", "unknown charge; do not retry")
                names.add(reserve.name)
                state["uncertain"].append(i)
                state["unknown_usage"].append(i)
                state["pending"].remove(i)
            require({f.name for f in root.iterdir()} == names, "non-contiguous journal")
            if command == "status" or (write and stop_after == len(rows)):
                return state
            require(write, f"incomplete journal at slot {i}")
            require(digest(inputs()[0]) == pin, "prepared input drift")
            if key is None:
                key = transport.project_key()
            now = time.time()
            require(when <= now and now + budget.SECONDS <= plan["deadline"], "wall time budget")
            require(i < plan["total"]["calls"] and all(
                (i + 1) * LIMITS[k] <= plan["total"][k] for k in ("input_tokens", "output_tokens")), "budget")
            booking = dict(**allocation, started=now)
            save(reserve, booking)
            result = transport.measure(slot["request"], key)
            if rows and "error" not in result and result["model"] != rows[0]["result"]["model"]:
                result["error"] = "model_drift"
            assessment = _assess(parent, slot, result["answer"]) if "answer" in result else None
            payload = dict(**record, result=result, assessment=assessment)
            save(path, dict(**payload, checksum=digest([booking, payload])))
        names.update([reserve.name, path.name])
        booking = load(reserve)
        require(booking == dict(**allocation, started=booking["started"]) and
                when <= booking["started"] <= plan["deadline"] - budget.SECONDS, "reservation drift")
        when = booking["started"]
        row = load(path)
        outcome = row["result"]
        assessment = _assess(parent, slot, outcome["answer"]) if "answer" in outcome else None
        payload = dict(**record, result=outcome, assessment=assessment)
        require(encode(row) == encode(dict(**payload, checksum=digest([booking, payload]))), "slot drift")
        state["pending"].remove(i)
        if not all(type(outcome.get(k)) is int for k in ("input_tokens", "output_tokens")):
            state["unknown_usage"].append(i)
        for k in state["observed"]:
            state["observed"][k] += outcome.get(k, 0)
        if "error" in outcome:
            require({f.name for f in root.iterdir()} == names, "records after failure")
            require(command == "status", f"stopped at slot {i}; do not retry")
            state["failed"].append(i)
            state["stop"] = {k: outcome[k] for k in ("error", "status", "type", "code") if k in outcome}
            return state
        require(outcome.get("status") == 200 and reader._safe(outcome) and reader._known_model(outcome["model"])
                and all(type(outcome[k]) is int and 0 < outcome[k] <= LIMITS[k]
                        for k in ("input_tokens", "output_tokens"))
                and type(outcome["ns"]) is int and outcome["ns"] >= 0, "invalid response or usage")
        require(not rows or outcome["model"] == rows[0]["result"]["model"], "model drift")
        previous = digest(row)
        rows.append(row)
        state["recorded"] += 1
    summary = root / "result.json"
    result = dict(**state, model=rows[0]["result"]["model"], final=previous, descriptive=_summary(rows))
    if write and not summary.exists():
        require({f.name for f in root.iterdir()} == names, "extra slot")
        save(summary, result)
    if command == "status" and not summary.exists():
        return dict(state, summary_pending=True)
    require({f.name for f in root.iterdir()} == names | {summary.name}, "incomplete or extra files")
    require(encode(load(summary)) == encode(result), "summary drift")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "resume", "audit", "status"])
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approve")
    args = parser.parse_args()
    print(encode(execute(args.command, live=args.live, approval=args.approve)))
