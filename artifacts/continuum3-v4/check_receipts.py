"""Автономная сверка очереди II, точных входов, проекций ответов и тарифа."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import statistics
import sys


def load(path):
    return json.loads(path.read_bytes())


def check(ok, text):
    if not ok:
        raise ValueError(text)


def content_hash(x):
    return sha256(json.dumps(x, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def validate(work):
    folder = work / "pilot"
    setup, plan = load(work / "prereg.json"), load(folder / "plan.json")
    seal = load(work / "assignments.json")
    slot_hash = plan.pop("plan_sha256")
    check(content_hash(plan) == slot_hash == seal["plan_sha256"], "plan hash")
    check(seal["prereg"] == content_hash(setup) and setup["phase"] == "final", "preregistration")
    ids = {x["slot_id"]: x for x in plan["slots"]}
    assignments = plan["assignments"]
    check(len(ids) == len(plan["slots"]) == plan["estimate"]["requests"], "slot count")
    check(len(assignments) == len({(a["project"], a["mirror"], a["branch"]) for a in assignments}) == 260,
          "unpaired project")
    basis = {s: [x for x in assignments if x["slot_id"] == s] for s in ids}
    for key, slot in ids.items():
        raw = (folder/"requests"/(slot["sha256"]+".json")).read_bytes()
        body = json.loads(raw)
        check(sha256(raw).hexdigest() == slot["sha256"] and len(raw) == slot["bytes"], "body")
        check(body["service_tier"] == "default" and not body["store"] and body["model"] == setup["reader"]["model"]
              and body["reasoning"]["effort"] == "xhigh" and body["max_output_tokens"] == 4096,
              "transport parameters")
        check(slot["input_cap"] == len(raw) + setup["reader"]["overhead"], "budget cap")
        check(len({(v["project"], v["branch"]) for v in basis[key]}) == 1, "cross-project reuse")
    uri = (folder/"queue.sqlite3").resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    try:
        db.execute("BEGIN")
        anchor = db.execute("SELECT plan_sha256,head FROM anchor").fetchall()
        entries = db.execute("SELECT id,payload,sha256 FROM events ORDER BY id").fetchall()
    finally:
        db.close()
    prior = slot_hash
    seen, attempts = set(), []
    ledger, status, unknown = Counter(), Counter(), None
    durations, price = [], Decimal(0)
    by_branch, by_group = {}, {}
    for i, (seq, raw, head) in enumerate(entries):
        event = json.loads(raw)
        check(seq == i+1 and sha256(raw).hexdigest() == head == content_hash(event)
              and event["previous"] == prior, "sequence or transaction hash")
        prior = head
        slot = plan["slots"][i//2]
        check(event["slot_id"] == slot["slot_id"], "out-of-order event")
        if not i % 2:
            check(event["type"] == "RESERVE" and event["sha256"] == slot["sha256"]
                  and event["limits"] == setup["limits"] and event["input_cap"] == slot["input_cap"],
                  "missing or altered reserve")
            attempts.append(slot["slot_id"])
            unknown = slot["slot_id"]
            continue
        if event["type"] != "RECEIPT":
            check(event["type"] in ("UNKNOWN", "REJECTED") and i == len(entries)-1, "retried unknown slot")
            if event["type"] == "REJECTED":
                unknown = None
            status[event["type"]] += 1
            continue
        unknown = None
        record = event["receipt"]
        check(record["response_id"] not in seen and record["model"] == setup["reader"]["model"]
              and record["effort"] == setup["reader"]["effort"], "provider identity")
        seen.add(record["response_id"])
        trace = load(folder/"receipts"/(slot["sha256"]+".json"))
        check(trace["response_id"] == record["response_id"] and trace["slot"] == slot["slot_id"]
              and trace["body_sha256"] == slot["sha256"] and trace["tier"] == "default"
              and trace["http_status"] == 200 and trace["status"] == record["status"]
              and trace["model"] == record["model"] and trace["effort"] == record["effort"],
              "trace identity")
        check(("".join(trace["output"]) if trace["output"] else None) == record["output_text"], "answer altered")
        u = trace["usage"]
        inputs, outputs = u["input_tokens"], u["output_tokens"]
        cached, thought = u["input_tokens_details"]["cached_tokens"], u["output_tokens_details"]["reasoning_tokens"]
        check(0 <= cached <= inputs <= slot["input_cap"] and 0 <= thought <= outputs <= 4096
              and inputs+outputs == u["total_tokens"], "invalid usage")
        units = dict(input_tokens=inputs, cached_tokens=cached, output_tokens=outputs, reasoning_tokens=thought)
        check(all(record[k] == v for k,v in units.items()), "usage changed")
        ledger.update(units)
        ledger.update(requests=1, elapsed_ns=event["elapsed_ns"], output_cap_hits=int(outputs == 4096))
        status[record["status"]] += 1
        durations.append(event["elapsed_ns"] / 1e9)
        # 0.75 / 0.075 / 4.50 USD за 1 млн, в тысячных доллара, без плавающей запятой.
        amount = Decimal(750*(inputs-cached) + 75*cached + 4500*outputs) / 1_000_000_000
        price += amount
        assignment = basis[slot["slot_id"]][0]
        for table, field in ((by_branch, "branch"), (by_group, "group")):
            table.setdefault(assignment[field], Counter()).update(
                **units, usd=amount, slots=1, elapsed_ns=event["elapsed_ns"],
                **{record["status"]: 1})
    check(anchor == [(slot_hash, prior)] and len(set(attempts)) == len(attempts), "terminal anchor")
    check(len(attempts) <= setup["limits"]["requests"] and price <= setup["limits"]["usd"], "approved amount")
    return dict(head=prior, attempts=len(attempts), known_receipts=len(seen), status=status, unknown_charge=unknown,
                unattempted=len(ids)-len(attempts), usage=ledger, by_branch=by_branch, by_group=by_group,
                median_seconds=statistics.median(durations) if durations else None,
                known_usd=price, total_usd=price if not unknown else None, invoice_usd=None)


if __name__ == "__main__":
    print(json.dumps(validate(Path(sys.argv[1])), indent=2, sort_keys=True, default=str))
