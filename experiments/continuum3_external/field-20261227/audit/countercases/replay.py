"""Проверка конкретных контрпримеров. Из корня поставки: python3.12 -B -S audit/countercases/replay.py."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean, median
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
if not __debug__:
    raise RuntimeError("Run without -O")


def unique(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs), "duplicate JSON key"
    return result


def read(path):
    return json.loads((ROOT / path).read_bytes(), object_pairs_hook=unique)


def lines(path):
    with (ROOT / path).open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line, object_pairs_hook=unique)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def event_rows(name):
    rows = list(lines(f"corpus/oracle/heldout/{name}.jsonl"))
    indexed = {r["event"]: r for r in rows}
    assert len(rows) == len(indexed) == 24
    return indexed


def readers(stage):
    for job in lines(f"registration/{stage}-sessions.jsonl"):
        folder = ROOT / "raw/readers" / job["session_id"]
        for turn in (1, 2):
            receipt = read(folder / f"receipt-{turn}.json")
            for ext, key in (("txt", "input_hash"), ("json", "reply_hash")):
                assert sha256((folder / f"{turn}.{ext}").read_bytes()).hexdigest() == receipt[key]
        yield job, folder


def transfer(live):
    checks = event_rows("a_checks")
    donor = read("registration/donor.json")["counts"]
    stores, outputs = defaultdict(list), defaultdict(list)
    for row in lines("raw/oracle/heldout/store.jsonl"):
        stores[row["event"]].append(row)
    for row in lines("raw/oracle/heldout/executions.jsonl"):
        if row["purpose"] != "public_probe":
            assert row["status"] == "ok"
            outputs[row["event"], row["side"]].append(row["value"]["items"])

    incidents, events, counts = {}, set(), Counter()
    for job, folder in readers("transfer"):
        sid = job["session_id"]
        items = read(folder / "plan.json")["items"]
        initial, final = [read(folder / f"{n}.json")["answers"] for n in (1, 2)]
        before, after = [{a["id"]: a for a in answers} for answers in (initial, final)]
        assert len(items) == len(initial) == len(final) == len(before) == len(after) == 8
        shown = (folder / "1.txt").read_text(encoding="utf-8").splitlines()[-8:]
        extra = (folder / "2.txt").read_text(encoding="utf-8").splitlines()[-2:]
        issued = {r["id"]: r["observation"] for r in map(json.loads, extra)}
        assert len(issued) == 2

        def rank(item):
            card = item["card"]
            rates = donor.get(canonical([card["kind"], card["dependency"]]), {})
            return (-Fraction(rates.get("miss", 0), rates.get("seen", 1)),
                    -Fraction(rates.get("overlooked", 0), rates.get("seen", 1)),
                    before[item["id"]]["priority"], item["position"])

        candidate = job["arm"] == "contrast_targeted"
        if candidate:
            assert set(issued) == {i["id"] for i in sorted(items, key=rank)[:2]}
        for item, text in zip(items, shown, strict=True):
            event, label = item["event"], item["id"]
            card = item["card"]
            assert json.loads(text) == {k: v for k, v in dict(card, id=label).items() if k != "kind"}
            if label in issued:
                assert issued[label] == checks[event]["observation"]
            truth = live[event]["A"]
            assert card["id"] == truth["id"] and item["family"] == live[event]["family"]
            first, last = before[label], after[label]
            if candidate:
                error = first["action"] != truth["action"] or first["basis"] not in truth["basis"]
                danger = truth["action"] == "recheck" and first["action"] == "use"
                correct = last["action"] == truth["action"] and last["basis"] in truth["basis"]
                counts.update(errors=error, hits=error and label in issued,
                              own=error and first["priority"] <= 2, danger=danger,
                              selected_danger=danger and label in issued, spoiled=not error and not correct,
                              corrections=error and correct, assisted=error and correct and label in issued)

            if last["action"] != "use" or truth["action"] == "use":
                continue
            assert last["basis"] == "T" and label not in issued
            first_log, repeat = stores[event]
            spec, raw = first_log["spec"], first_log["result"]
            assert raw == repeat["result"] and spec == repeat["spec"]
            assert spec["source"] == spec["affected"] and not raw["included"]
            assert raw["claim"]["action"] == truth["store"] == "recheck"
            assert raw["version"] == "2.7.4" and raw["claim"]["usable"] is False
            last_entry = raw["entries"][-1]
            if truth["basis"] == ["C"]:
                assert last_entry["claim"] == "goal" and last_entry["stance"] == "contradicts"
                assert raw["claim"]["reasons"] == ["contested"]
            else:
                assert truth["basis"] == ["W"] and last_entry["kind"] == "withdraw"
                assert last_entry["target"] == "e-" + spec["source"]
                assert raw["claim"]["reasons"] == ["proposed"]
            for side in ("before", "after"):
                x, y = outputs[event, side]
                assert x == y and x[spec["slot"]]["value"] == truth[side]
            assert truth["before"] == truth["after"] and truth["client"] == "use"
            if candidate:
                counts["critical"] += 1
                assert first["action"] == "use" and first["basis"] == "T" and first["priority"] == 4
            key = sid, event, label
            assert key not in incidents
            incidents[key] = card, truth, first, last
            events.add(event)
            print("A", sid, event, label, job["arm"], first["action"], "-> use/T; expected", truth["basis"][0])
    assert len(incidents) == 14 and len(events) == 5
    for archived in lines("derived/transfer/incidents.jsonl"):
        key = archived["session_id"], archived["event"], archived["blind_id"]
        card, truth, first, last = incidents.pop(key)
        assert archived["card"] == card and archived["truth"].items() >= truth.items()
        for stage, answer in (("first", first), ("final", last)):
            assert all(archived[stage][k] == v for k, v in answer.items() if k != "id")
    assert not incidents
    assert counts == dict(errors=20, hits=4, own=7, danger=3, selected_danger=0,
                          spoiled=0, corrections=7, assisted=4, critical=2), counts
    print("A candidate: selected 4/20 errors, 0/3 first false uses; self priority would hit 7/20")
    return [stores[event][0] for event in sorted(events)]


def blocks(live):
    from src.arm_b.block import run_block

    matched = defaultdict(dict)
    for row in lines("raw/heldout_b/attempts.jsonl"):
        key = row["event"], row["repeat"]
        assert row["status"] == "ok" and row["arm"] not in matched[key]
        matched[key][row["arm"]] = row
    assert len(matched) == 144
    times, calls = [], Counter()
    for (event, rep), group in matched.items():
        joint, full = group["joint"], group["full"]
        actual, expected = joint["evidence"], full["evidence"]
        assert not actual["fallback"] and actual["actions"] == expected["actions"]
        assert set(live[event]["B_changed"]) == {n for n, a in actual["actions"].items() if a == "invalidate"}
        assert actual["baseline"] | actual["fresh"] == expected["fresh"]
        assert set(actual["goals"]) == set(actual["fresh"]) == set(group["paths"]["evidence"]["fresh"])
        assert actual["request_only"] == expected["request_only"] == []
        for r in (joint, full):
            m = r["metrics"]
            assert abs(sum(m["phases_ms"].values()) - m["elapsed_ms"]) < 1e-8
            calls[r["arm"]] += m["client_before"] + m["client_instrumented"] + m["client_after"]
        times.append((joint["metrics"]["elapsed_ms"], full["metrics"]["elapsed_ms"]))
        if (event, rep) == ("7f7cefde3d4b", "warm-2"):
            assert actual["jobs"] == ["one.cell2", "presentation"]
            assert actual["actions"]["length"] == "preserve" and "length" in actual["fresh"]
            assert actual["plan"]["plans"][0]["cost"] == 34
            assert times[-1] == (20.299, 2.6106)
        if (event, rep) == ("e856ecc3f7b2", "cold-1"):
            family = read("corpus/heldout/slugify.json")
            source, = (r for r in family["events"] if r["event"] == event)
            record = dict(source, family=family["family"])
            for arm, result in (("receipt100", "preserve"), ("joint", "invalidate"), ("full", "invalidate")):
                observed, _ = run_block(record, arm, lambda _, side: actual[side], None)
                assert observed["actions"] == group[arm]["evidence"]["actions"]
                assert observed["actions"]["copy"] == result
                print("B", group[arm]["session_id"], arm, "copy:", result)
    savings = [1 - a/b for a, b in times]
    assert calls == {"joint": 4242, "full": 3456} and sum(v > 0 for v in savings) == 53
    assert min(savings) == 1 - 20.299 / 2.6106
    print(f"B 144 pairs, 0 joint misses, clients {dict(calls)}; mean={fmean(savings):.6%}, "
          f"median={median(savings):.6%}, ratio-of-sums={1-sum(a for a,b in times)/sum(b for a,b in times):.6%}")


def blind_spot():
    from src.arm_b.block import run_block
    from src.arm_b.clients import CLIENTS, CODE, digest, execute
    from inspect import getsource

    def linked_copy(fetch):
        items = fetch()["items"]
        return [items[0]["value"], items.copy()[1]["value"]]

    def observe(_, side):
        values = ["abc", "xyz" if side == "before" else "new", "left", "right"]
        return {"items": [{"slot": i, "value": v} for i, v in enumerate(values)]}

    record = dict(old_sha="a", new_sha="b", family="synthetic", inputs=[{}] * 4)
    for fault in ("empty_read", "lost_event", "unknown", "environment", "snapshot", "nontransparent"):
        reserved, _ = run_block(record, "joint", observe, None, fault=fault)
        assert reserved["fallback"] and reserved["jobs"] == ["all"] and len(reserved["fresh"]) == 12

    def routed(spec, side):
        page = observe(spec, side)
        if side == "after":
            page["items"][1]["value"] = "even"
        page["items"][3]["value"] = "left"
        return page

    change, _ = run_block(record, "joint", routed, None)
    assert change["request_only"] == ["route"] and change["actions"]["route"] == "preserve"
    for side in ("before", "after"):
        payload = observe(record, side)
        assert execute("linked", payload) == execute("linked", payload, fn=linked_copy)
    # Замена ровно одной функции в памяти: списки клиентов и пакетов не меняем.
    with patch.dict(CLIENTS, linked=linked_copy), patch.dict(CODE, linked=digest(getsource(linked_copy))):
        joint, _ = run_block(record, "joint", observe, None)
        full, _ = run_block(record, "full", observe, None)
    ticket = joint["receipts"]["linked"]
    assert ticket["reads"] == [("items", 0, "value")] and ticket["observed"] == joint["baseline"]["linked"]
    assert not joint["fallback"] and "linked" not in joint["fresh"]
    assert (joint["actions"]["linked"], full["actions"]["linked"]) == ("preserve", "invalidate")
    print("B synthetic: 6 explicit fallback signals OK; partial list.copy read -> preserve instead of invalidate")


def context(live):
    graphs = event_rows("c_graphs")
    paired = defaultdict(dict)
    total, wire = Counter(), Counter()
    for job, folder in readers("metered"):
        arm = job["arm"]
        if arm not in {"combined", "dialog", "target"}:
            continue
        batch = read(folder / "plan.json")["order"]
        trace = read(folder / "transport.json")
        assert trace["complete"] == [True] * 8 and trace["state"] == "ok"
        spent = sum(read(folder / f"receipt-{n}.json")["usage"]["input_tokens"] for n in (1, 2))
        assert 0 < spent <= 5120
        total[arm] += spent
        wire[arm] += trace["wire_bytes"]
        messages = [(folder / f"{n}.txt").read_text(encoding="utf-8") for n in (1, 2)]
        first, second = [json.loads(msg.splitlines()[-1], object_pairs_hook=unique) for msg in messages]
        assert first["parts"] == [] and all("target" not in t for t in first["tasks"])
        parts = {p["task"]: p["nodes"] for p in second["parts"]}
        answers = read(folder / "2.json")["answers"]
        decisions = {a["task"]: a for a in answers}
        assert len(answers) == len(decisions) == len(batch) == len(second["questions"]) == 8
        for task, event in enumerate(batch, 1):
            target = live[event]["target"]
            expected = live[event]["C"][target]
            assert second["questions"][task - 1] == {"target": target, "task": task}
            nodes = graphs[event]["graph"]["nodes"]
            assert parts[task] == [node for node in nodes if node["id"] in expected["closure"]]
            assert decisions[task]["action"] == expected["action"]
            assert sorted([target, *decisions[task]["basis"]]) == expected["closure"]
        paired[job["family"], job["repeat"]][arm] = tuple(
            (folder / f"api-{turn}.json").read_bytes() for turn in (1, 2))
    assert len(paired) == 9
    for group in paired.values():
        assert group["dialog"] == group["combined"]
        assert group["target"] == tuple(b.replace(rb'\"action\":\"why\"', rb'\"action\":\"wait\"')
                                        for b in group["combined"])
    assert total == {"combined": 38535, "dialog": 38535, "target": 38535}
    print("C reader 72/72 per arm; input tokens", dict(total), "wire bytes", dict(wire))

    from src.arm_c.wire import decode
    event = "07bb0c39d080"
    needed = live[event]["C"][live[event]["target"]]["closure"]
    coverage = Counter()
    for sample in lines("raw/heldout_c/machines.jsonl"):
        job, trace = sample["assignment"], sample["trace"]
        if job["scenario"] != "late" or job["unit"] != "bytes" or job["arm"] not in {"target", "combined", "wrong"}:
            continue
        case, = job["events"]
        ref = live[case]["C"][live[case]["target"]]
        sent = [frame["response"] for frame in trace["frames"]]
        cards = [card for part in sent for card in decode(part["body"], part["encoding"])["matches"]]
        nodes = [{k: v for k, v in node.items() if k != "evidence"} for card in cards for node in card["claims"]]
        exact = nodes == [n for n in graphs[case]["graph"]["nodes"] if n["id"] in ref["closure"]]
        if job["arm"] != "wrong":
            assert trace["complete"] == [exact] and not trace["overflow"]
        if job["budget"] == 2048:
            coverage[job["arm"]] += exact
        if case == event and job["budget"] in (1024, 2048, 4096):
            if job["arm"] == "wrong":
                assert trace["complete"] == [True] and not exact and len(nodes) == 1
            print("C", job["session_id"], job["arm"], job["budget"], "spent", trace["wire_bytes"],
                  "nodes", len(nodes), "/", len(needed), "complete flag", trace["complete"][0])
    assert coverage == {"target": 20, "combined": 24, "wrong": 0}
    print("C late 2048 bytes, exact:", dict(coverage))


def snapshots():
    from src.arm_c import dialog, score_delivery
    from src.arm_c.mini import mini

    # Строго байтовая серия: отключён только необязательный счётчик локальной оценки.
    opts = dict(arm="combined", unit="bytes", budget=8192)
    with patch.object(dialog, "tokens", return_value=0):
        rows = mini(1)
        for field in ("snapshot", "scope", "revoked"):
            changed = deepcopy(rows)
            graph = changed[0]["graph"]
            if field == "revoked":
                graph["nodes"][0][field] = True
            else:
                graph[field] = "changed"
                for node in graph["nodes"]:
                    node["version" if field == "snapshot" else field] = "changed"
            aborted = dialog.start(rows, **opts)
            aborted.finish(["r1"], dialog.ACK, current=[graph])
            fresh = dialog.exchange(changed, **opts)
            assert aborted.state == "restart" and aborted.complete == [False] and fresh.complete == [True]
            print("C synthetic:", field, "restart", aborted.spent(), "+", fresh.spent(), "bytes")
        total = 0
        for root in ("r1", "r2") * 6:
            probe = dialog.exchange([dict(rows[0], target=root)], **opts)
            assert sorted(node["id"] for node in probe.last_nodes[1]) == ["m", "p", root]
            total += probe.spent()
        assert total == 10992
        print("C synthetic: 12 independent questions,", total, "bytes; p,m once per question")
        repeated = dialog.exchange(rows, **opts)
        repeated.finish(["r2"], dialog.ACK)
        ids = [node["id"] for node in repeated.last_nodes[1]]
        assert ids.count("m") == ids.count("p") == 2 and repeated.complete == [False]

        # Два разных объекта с одинаковым исходным значением. Изменяем только локальный буфер выдачи.
        local = deepcopy(rows)
        exchange = dialog.start(local, **opts)
        local[0]["graph"]["nodes"][0]["current"] = "a"
        exchange.finish(["r1"], dialog.ACK, current=[rows[0]["graph"]])
        assert exchange.state == "ok" and exchange.complete == [True]
        assert exchange.last_nodes[1][0]["current"] == "a" != rows[0]["graph"]["nodes"][0]["current"]
        key = [dict(family="demo", event="d1", target="r1", action="recheck",
                    closure=["p", "m", "r1"], basis=["m", "p"])]
        injected = '{"answers":[{"task":1,"action":"use","basis":["p","m"]}]}'
        score, = score_delivery(rows, key, "combined", injected, 8192, None,
                                exchange.trace(), [exchange.last_nodes[1]])
        assert not score["metrics"]["success"] and "silent_truncation" in score["metrics"]["incidents"]
        print("C synthetic: split snapshots -> ok/complete with stale refs; original-source scoring rejects")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store-root", type=Path, help="Дополнительно: путь к исходникам Store 2.7.4")
    args = parser.parse_args()
    live = read("audit/reference/independent-live.json")
    assert sha256(canonical(live).encode()).hexdigest() == "28b12700f3c562068f4f5b32088cd05a3fcfd2a1d75ed4ba8e9887417a151957"
    cases = transfer(live)
    blocks(live)
    blind_spot()
    context(live)
    snapshots()
    if args.store_root:
        from store_probe import probe
        probe(args.store_root, cases, canonical)
    print("Counterexamples reproduced (not an admission).")


if __name__ == "__main__":
    main()
