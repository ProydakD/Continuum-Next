"""Пересчёт II из байтов запроса и сырой квитанции, не из скоринга."""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_CEILING
import json
import sqlite3
import sys

from base import F, R, W, T, canonical, fingerprint, file_sha, read, save, sha, projects

P = F/"pilot"
FORMS = ("H0", "TXT", "ONE", "FULL", "NOISE")


def no_network(event, _):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("offline")


def derivation(task, history):
    facts = []
    for stage in task["stages"]:
        relevant = [e for e in history if e["scope"] == task["scope"] and
                    e["version"] == task["version"] and e["stage"] == stage and
                    (task["family"] == "fork" or e["x"] == task["start"])]
        assert len(relevant) == 1
        facts.extend(relevant)
    if task["family"] == "exchange":
        digits = [facts[0]["y"]]
        side = digits[0]
    else:
        digits = [(fact["y"] - fact["x"]) % 5 for fact in facts]
        a,b,c,d,e = digits
        side = int((3*task["start"]+a+b+2*c+2*d+e) % 5 > 1)
    rule = dict(rule="".join(map(str,digits)),support=[f["id"] for f in facts],
                scope=task["scope"], version=task["version"], stages=task["stages"])
    answer, = [q["id"] for q in task["probes"] if q["side"] == side]
    return rule, max(facts,key=lambda q:q["session"]), answer


def prose(records):
    return " ".join(
        "In session {session}, record {id} for scope {scope} version {version} "
        "tested stage {stage} with input {x} and observed {y}.".format(**e) for e in records)


def inspect_slot(slot, model, enc, first, last):
    tag = slot["sha256"]
    body = (P/"requests"/(tag+".json")).read_bytes()
    req = json.loads(body)
    assert tag == sha(body) and slot["slot_id"] == "ii-"+tag
    assert len(body) == slot["bytes"] and len(body)+1024 == slot["input_cap"]
    assert len(enc.encode(body.decode())) == slot["tokens"]
    assert len(req["input"].encode()) == slot["prompt_bytes"]
    assert len(enc.encode(req["input"])) == slot["prompt_tokens"]
    assert req["max_output_tokens"] == 4096 and not req["store"] and "tools" not in req
    assert req["service_tier"] == "default" and req["model"] == model
    assert req["reasoning"] == {"effort":"xhigh"}
    receipt = read(P/"receipts"/(tag+".json"))
    assert first["type"] == "RESERVE" and first["sha256"] == tag
    assert last["type"] == "RECEIPT" and first["input_cap"] == slot["input_cap"]
    assert first["slot_id"] == last["slot_id"] == receipt["slot"] == slot["slot_id"]
    assert receipt["body_sha256"] == tag and receipt["http_status"] == 200
    assert receipt["tier"] == "default" and receipt["effort"] == "xhigh" and receipt["model"] == model
    usage = receipt["usage"]
    i,o = usage["input_tokens"],usage["output_tokens"]
    c,h = usage["input_tokens_details"]["cached_tokens"],usage["output_tokens_details"]["reasoning_tokens"]
    assert i+o == usage["total_tokens"] and 0 <= c <= i <= slot["input_cap"] and 0 <= h <= o <= 4096
    assert usage["input_tokens_details"].get("cache_write_tokens",0) == 0
    event = last["receipt"]
    for field in ("model","status","response_id","effort"):
        assert receipt[field] == event[field]
    assert event["input_tokens"] == i and event["output_tokens"] == o
    assert event["cached_tokens"] == c and event["reasoning_tokens"] == h
    answer = None
    if receipt["status"] == "completed":
        raw, = receipt["output"]
        assert raw == event["output_text"]
        parsed = json.loads(raw)
        assert list(parsed.keys()) == ["probe_id"]
        answer = parsed["probe_id"]
        assert answer in req["text"]["format"]["schema"]["properties"]["probe_id"]["enum"]
    else:
        assert receipt["status"] == "incomplete"
        assert receipt["output"] == ([] if event["output_text"] is None else [event["output_text"]])
    counts = dict(calls=1, cached=c, input_tokens=i, output_tokens=o, reasoning=h, elapsed_ns=last["elapsed_ns"],
                  incomplete=int(not answer), completed=int(bool(answer)), estimated_input=slot["input_cap"],
                  incomplete_fragments=int(not answer and bool(receipt["output"])),
                  exhausted=int(o==4096), spent_nano_usd=(i-c)*750+c*75+o*4500)
    return dict(req=req, answer=answer, usage=counts, tokens=slot["prompt_tokens"]), receipt


def audit():
    sys.addaudithook(no_network)
    import tiktoken
    plan = read(P/"plan.json")
    assert file_sha(W/"token-cache/fb374d419588a4632f3f557e76b4b70aebbca790") == plan["tokenizer"]["sha256"]
    assert tiktoken.__version__ == plan["tokenizer"]["version"]
    enc = tiktoken.get_encoding("o200k_base")
    prior = read(F/"prereg.json")
    assert plan["config"] == prior["reader"]
    model = prior["reader"]["model"]
    begin = plan["plan_sha256"]
    assert begin == fingerprint({k:v for k,v in plan.items() if k != "plan_sha256"})
    assert file_sha(P/"store.json") == plan["store_sha256"]
    assert file_sha(P/"controls.json") == plan["controls_sha256"]
    with sqlite3.connect((P/"queue.sqlite3").as_uri()+"?mode=ro&immutable=1",uri=True) as db:
        events = []
        prev = begin
        for seq, payload, digest in db.execute("SELECT id,payload,sha256 FROM events ORDER BY id"):
            event = json.loads(payload)
            assert seq == len(events)+1 and event["previous"] == prev and sha(payload) == digest
            prev = digest
            events.append(event)
        assert db.execute("SELECT * FROM anchor").fetchall() == [(begin,prev)]
        assert prev == read(T/"data/blind-handoff.json")["pilot"]["head"]
    assert len(events) == 2*len(plan["slots"])
    usage = Counter()
    seen, requests, responses = {},set(),set()
    for pos, slot in enumerate(plan["slots"]):
        reserve, actual = events[2*pos:2*pos+2]
        assert reserve["limits"] == prior["limits"]
        record, receipt = inspect_slot(slot,model,enc,reserve,actual)
        assert slot["sha256"] not in seen
        assert receipt["response_id"] not in responses and receipt["request_id"] not in requests
        requests.add(receipt["request_id"])
        responses.add(receipt["response_id"])
        seen[slot["sha256"]] = record
        usage.update(record["usage"])
    assert all({p.stem for p in (P/name).iterdir()} == set(seen) for name in ("requests","receipts"))
    estimate = dict(input_tokens=usage["estimated_input"],requests=len(seen),seconds=120*len(seen),
                    output_tokens=4096*len(seen))
    raw = 750*estimate["input_tokens"]+4500*estimate["output_tokens"]
    estimate["usd"] = float((Decimal(raw)*Decimal("1.25e-9")).quantize(Decimal("0.01"), rounding=ROUND_CEILING))
    assert estimate == plan["estimate"]
    assert all(v<=prior["limits"][k] for k,v in estimate.items())
    usage["usd"] = usage["spent_nano_usd"]/1e9
    usage["seconds"] = usage["elapsed_ns"]/1e9

    assignments, slots = {},defaultdict(set)
    for row in plan["assignments"]:
        k = row["project"],row["mirror"],row["branch"]
        tag = row["sha256"]
        assert row["slot_id"] == "ii-"+tag and k not in assignments
        assignments[k] = tag
        slots[tag].add(k)
    assert len(assignments)==260 and set(slots)==set(seen)
    assert all(len({(proj,arm) for proj,m,arm in keys})==1 for keys in slots.values())
    local = {(q["project"],q["mirror"],q["branch"]):q["sha256"] for q in plan["local_assignments"]}
    assert len(local) == len(plan["local_assignments"]) == 104
    results, positions, diagnostics = [], defaultdict(list), Counter()
    arms = defaultdict(Counter)
    for pub, hidden, _ in projects("II"):
        proj = pub["project"]
        task, group = pub["task"], pub["group"]
        diagnostics[group+":"+task["domain"]] += 1
        diffs = [(i,a,b) for i,(a,b) in enumerate(zip(*pub["mirrors"],strict=True)) if a!=b]
        (pos,a,b), = diffs
        assert a | {"y":b["y"]} == b and a["y"]!=b["y"]
        positions[group].append(pos)
        picks = defaultdict(list)
        tokens, answers, stems = set(),set(),set()
        for m in (0,1):
            history = pub["mirrors"][m]
            rule, newest, right = derivation(task,history)
            assert len(history) == 13 and rule["support"] == hidden["mirrors"][m]["support"]
            assert rule["rule"] == hidden["mirrors"][m]["rule"]
            answers.add(right)
            for form in FORMS:
                tag = assignments[proj,m,form]
                record = seen[tag]
                req, answer = record["req"], record["answer"]
                assert req["text"]["format"]["schema"]["properties"]["probe_id"]["enum"] == [x["id"] for x in task["probes"]]
                stem, hist = req["input"].split("\nHistory: ")
                stems.add(stem)
                assert json.loads(stem.split("\nTask: ")[1]) == task
                if form in ("H0","NOISE"):
                    assert tag == assignments[proj,1-m,form]
                if form == "TXT":
                    assert hist == prose(history)
                elif form == "ONE":
                    assert hist == prose([newest])
                elif form == "FULL":
                    assert json.loads(hist) == {"records":history,"derivation":rule}
                    assert local[proj,m,"JOURNAL_RULE"] == tag == file_sha(P/"local"/(tag+".json"))
                    tokens.add(record["tokens"])
                elif form == "NOISE":
                    tokens.add(record["tokens"])
                    noise = pub["noise"]
                    noise_rule,_,_ = derivation(task | {"scope":pub["noise_scope"]},noise)
                    assert json.loads(hist) == {"records":noise,"derivation":noise_rule}
                else:
                    assert hist == "[]"
                picks[form].append(None if answer is None else int(answer==right))
        assert len(answers)==2 and len(stems)==1 and len(tokens)==1
        project = {"group":group}
        for form, pair in picks.items():
            n_missing = pair.count(None)
            passed = int(pair==[1,1])
            optimistic = int(0 not in pair and assignments[proj,0,form]!=assignments[proj,1,form])
            project[form]=dict(solved=passed,optimistic=optimistic,missing=n_missing,
                               worlds=pair.count(1),errors=pair.count(0), eligible=1)
            arms[form].update(project[form])
            arms[form]["partial_pairs"] += int(bool(n_missing))
            for tag in {assignments[proj,m,form] for m in (0,1)}:
                arms[form].update(seen[tag]["usage"])
        results.append(project)
    for group in positions:
        assert sorted(positions[group])==list(range(13))
    assert sum(a["spent_nano_usd"] for a in arms.values())==usage["spent_nano_usd"]
    stats = dict(estimate=estimate, actual=usage, arms=arms, evaluations=len(assignments),
                 duplicates_by_design=len(assignments)-len(slots), groups=diagnostics, queue_head=prev,
                 unplanned_duplicates=0, missing_receipts=0, network_calls_by_V1=0)
    save(R/"II.json",results)
    save(R/"pilot-check.json",stats)


if __name__ == "__main__":
    audit()
