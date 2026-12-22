"""Дополнительная проверка стоимостей, измерений и связей двух документов с журналами."""
from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(BASE.parents[1]))
from experiments.continuum3_v3.codec import digest, file_hash, load, require, save, wire
from experiments.continuum3_v3.m.adapter import check_receipt


def event(events, task, rev, head):
    matched, = (e for e in events if e["task_id"] == task and e["revision"] == rev)
    require(matched["digest"] == head, "foreign reference")
    return matched


def verify_quote(quote, info, remember, mode):
    events = check_receipt(quote["receipt"])
    trial = quote["trial"]
    steps = trial["steps"]
    p = info["packet"]
    # В no_choice пара оплачена и записана. strong не читает её даже при публикации.
    # Проверяем журнал и действительно выданный пакет независимо друг от друга.
    recorded = [item["text"] for e in events for item in e["payload"].get("entries", [])
                if item["kind"] == "evidence" and item["id"] in ("row.0", "row.1")]
    require(recorded == ([wire(v) for v in info["history"][0]["rows"]] if remember else []),
            "wrong retained history")
    pair = info["history"] if remember and mode != "strong" else []
    observations = []
    for step in steps:
        require(step["request"] == wire(dict(packet=p, history=pair, observations=observations)),
                "wrong quote input")
        if "observation" in step:
            obs = step["observation"]
            probe, = (pr for pr in p["probes"] if pr["id"] == step["proposal"]["probe_id"])
            truth = info["truth"]
            require(obs == dict(x=probe["x"], id=probe["id"], y=p["base"]+truth["rate"]*probe["x"][truth["field"]]),
                    "invalid meter value")
            observations.append(obs)
    binding = quote["rule"]
    if remember and mode == "strong":
        # Отдельная сверка по уже записанным измерениям: даже возврат истории
        # только на стадии публикации не сделал бы первую пробу достаточной.
        from experiments.continuum3_v3.o.oracle import compatible
        require(len(observations) == 2 and
                len(compatible(p, info["history"], observations[:1])) == 2 and
                compatible(p, info["history"], observations) == [info["truth"]],
                "publication alone would distinguish the tariff")
    published = event(events, binding["id"], binding["revision"], binding["head"])["payload"]["rule"]
    origin = published["origin"]
    require(origin["task_id"] == binding["origin"] and origin["claim"] == "K"
            and origin["evidence"] == "proof" and published["key"] == "K", "wrong quotation origin")
    proof = event(events, origin["task_id"], origin["revision"], origin["head"])["payload"]["entries"]
    samples = [p["initial"], *observations, info["calibration"]]
    require([json.loads(r["text"]) for r in proof if r["id"].startswith("obs.")] == samples, "wrong measurements")
    require(proof[-1]["text"] == digest(trial["assessment"]) and proof[-1]["id"] == "proof", "proof mismatch")
    expected = dict(scope=p["scope"], formula=info["truth"], basis=[row["id"] for row in samples])
    require(published["text"] == wire(expected) == wire(binding["proof"]) == proof[-2]["text"], "wrong rule K")
    require(trial["assessment"]["released"] and trial["assessment"]["accepted"], "unjustified publication")
    return [obs["id"] for obs in observations], len(events)


def verify_document(doc, entries, quote, divisor):
    relation = quote["rule"]
    require(doc["k"] == relation, "unrelated quote")
    k = relation["proof"]["formula"]
    args = dict(quantity=str(doc["document"][k["field"]]), price=k["rate"])
    plan = doc["plan"]
    require(doc["action"]["args"] == args == plan["args"] and doc["action"]["basis"] == plan["basis"]
            and plan["ids"] == list("ABC"), "wrong document bindings")
    values = []
    for key, entry in zip("ABC", plan["basis"], strict=True):
        ref = entry["ref"]
        publication = event(entries, ref["rule_id"], ref["rule_revision"], ref["rule_head"])
        stored = publication["payload"]["rule"]
        source = stored["origin"]
        require(stored["key"] == entry["id"] == key and source["task_id"] == ref["task_id"]
                and source["revision"] == ref["revision"] and source["head"] == ref["head"]
                and ref["evidence_ids"] == [source["evidence"]] and ref["claim_id"] == source["claim"] == key,
                "reference does not match publication")
        event(entries, ref["task_id"], ref["revision"], ref["head"])
        match, = (r for e in entries if e["task_id"] == ref["task_id"] and e["revision"] == ref["evidence_revision"]
                  for r in e["payload"].get("entries", []) if r["id"] == source["evidence"] and r["kind"] == "evidence")
        raw = json.loads(match["text"])
        require(match["source"] == key and digest(raw) == entry["scope"]["version"]
                and wire(raw["value"]) == stored["text"], "primary evidence differs")
        values.append(raw["value"])
    require(values == [{"format": "str"}, {"divisor": divisor}, {"op": "refund"}], "unverified refund rule")
    q, remainder = divmod(k["rate"], divisor)
    amount = int(args["quantity"])*(q+int(2*remainder >= divisor))
    require(doc["action"]["action"] == "ANSWER" and wire(doc["action"]["value"]) == wire(amount), "wrong total")
    return amount


def analyze(data):
    summary = {}
    for branch, row in data["branches"].items():
        remember = branch not in ("none", "all_off", "no_history")
        mode = "strong" if branch in ("none", "no_choice", "all_off") else "relevant" if branch == "note" else "p2"
        require(row["remember"] == remember and row["policy"] == mode and row["use_exec"] ==
                (branch in ("plan", "no_history", "no_choice")), "wrong branch")
        ledger = [check_receipt(r) for r in row["ledger"]]
        require(len(ledger) == len(row["quotes"]) == (1 if remember else 2), "missing ledger")
        events = sum(map(len, ledger))
        probes = []
        for quote in row["quotes"]:
            ids, n = verify_quote(quote, data["world"], remember, mode)
            probes.append(ids)
            events += n
        first = verify_document(row["first"], ledger[0], row["quotes"][0], 3)
        second = verify_document(row["second"], ledger[-1], row["quotes"][-1], 4)
        preserved = sorted(k for k, v in row["frozen"]["nodes"].items() if v["action"] == "use")
        refusal = row["blocked"]
        require(preserved == ["A", "D"] and refusal["action"] == "RECHECK" and refusal["requested"] == ["B"]
                and not refusal["basis"] and refusal["preserved"] == [row["first"]["plan"]["basis"][0]],
                "stale decision")
        observed = Counter(r["source"] for stream in ledger for e in stream
                           for r in e["payload"].get("entries", []) if r["kind"] == "evidence"
                           and r["id"].startswith("read."))
        require(observed == (Counter("ABCDNBC") if remember else Counter("ABCDN"*2)), "missing or repeated measurements")
        cost = dict(past=2, seed=5, current_initial=len(probes), probes=sum(map(len, probes)),
                    calibration=len(probes), restore=sum(observed.values())-5)
        require(cost == row["cost"] and sum(cost.values()) == row["total"], "accounting mismatch")
        summary[branch] = dict(probe_ids=probes, read=observed, events=events, first=first, source="B", second=second,
                               cost=cost, total=sum(cost.values()), errors=0, seconds=row["ns"]/1e9)
    return summary


if __name__ == "__main__":
    path = BASE / "final/joint.json.gz"
    data = load(path)
    require(data["planner"] == load(BASE / "final/decision.json")["chosen"] == "p2", "wrong finalist")
    result = dict(sha256=file_hash(path), branches=analyze(data))
    target = HERE / "joint-ledgers.json"
    if not target.exists():
        save(target, result)
    require(wire(load(target)) == wire(result), "joint audit drift")
    print(wire({name: row["total"] for name, row in result["branches"].items()}))
