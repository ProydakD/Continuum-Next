"""Сопоставление исходных журналов двух прогонов. Не импортирует проверяемый пакет."""
from collections import Counter
import json
from pathlib import Path
import re
import sys
import uuid

from replay import FIXTURE, SALTS, encode, read, save, sha


RESULTS = {
    "open": "5f5ef8d98d79ddf0630b530bee6ce228aa764fc9e6b7fa4d21f54cde5d3db5ec",
    "selection": "4781228c8a7fb83f4eea2691bc9758b5dde71f43db880a84f24f27ba515cb2e3",
}


def digest(item):
    return sha(encode(item))


def unseal(row, key):
    expected = row.pop(key)
    assert expected == digest(row)


def stable(item):
    """Только для сводок и стоимости R; не применяется к исходным событиям."""
    if isinstance(item, list):
        return [stable(v) for v in item]
    if isinstance(item, dict):
        return {k: stable(v) for k, v in item.items()
                if not k.endswith("_ns") and k not in {"ns", "wall_break_even", "peak", "db_bytes", "metrics"}}
    return item


class Ledger:
    def __init__(self, counts):
        self.heads = {}
        self.revisions = Counter()
        self.names = {"0" * 64: "origin"}
        self.seq = 0
        self.anchor = None
        self.counts = counts

    def append(self, receipt):
        for event in receipt["events"]:
            self.seq += 1
            id_ = event["task_id"]
            self.revisions[id_] += 1
            assert event["workspace"] == "lab" and event["seq"] == self.seq
            assert self.revisions[id_] == event["revision"]
            assert event["previous"] == self.heads.get(id_, "0" * 64)
            assert digest({k: v for k, v in event.items() if k != "digest"}) == event["digest"]
            self.heads[id_] = event["digest"]
            if event["action"] == "created":
                assert uuid.UUID(hex=id_).version == 4 and id_ not in self.names
                self.names[id_] = f"task@{self.seq}"
                self.counts["uuid"] += 1
                self.counts.setdefault("identifiers", []).append(id_)
            self.names[event["digest"]] = f"event@{self.seq}"
            at = event.pop("at")
            assert isinstance(at, int)
            self.counts.setdefault("clocks", []).append(at)
            self.counts["events"] += 1
        self.anchor = digest({"heads": self.heads, "workspace": "lab"})
        self.names[self.anchor] = f"anchor@{self.seq}"
        assert receipt["audit"] == dict(anchor=self.anchor, workspace="lab", tasks=len(self.heads), events=self.seq)
        self.counts["receipts"] += 1

    def pair_delta(self, delta, pairs, elapsed):
        receipt = delta["receipt"]
        self.append(receipt)
        events = receipt["events"]
        assert len(events) == 4 * len(pairs)
        for i, (ref, (pair, fresh)) in enumerate(zip(delta["refs"], pairs, strict=True)):
            chain = events[4*i:4*i+4]
            assert [e["action"] for e in chain] == ["created", "claimed", "checkpointed", "completed"]
            assert all(e["task_id"] == ref["task_id"] and e["actor"] == ("h-recovery" if fresh else "h")
                       for e in chain)
            assert ref == dict(task_id=chain[-1]["task_id"], revision=4, head=chain[-1]["digest"], seq=chain[-1]["seq"])
            entries = chain[2]["payload"]["entries"]
            for j, reading in enumerate(pair["rows"]):
                assert json.loads(entries[2*j]["text"]) == pair["scope"]
                assert json.loads(entries[2*j+1]["text"]) == reading
            self.counts["H_pair_refs"] += 1
            self.counts["renewals"] += fresh
            ref["task_id"] = self.names[ref["task_id"]]
            ref["head"] = self.names[ref["head"]]
        for event in events:
            for field in ("task_id", "digest", "previous"):
                event[field] = self.names[event[field]]
        receipt["audit"]["anchor"] = self.names[self.anchor]
        elapsed["journal_write_ns"] += delta.pop("write_ns")
        size = delta.pop("bytes")
        elapsed.setdefault("databases", []).append(size)
        elapsed["largest_db"] = max(elapsed["largest_db"], size)


def reader(data, counts, elapsed):
    ledger = Ledger(counts)
    ledger.append(data["receipt"])
    assert data["snapshot"]["anchor"] == ledger.anchor
    for row in data["raw"]:
        ref = row["ref"]
        assert row["scope"]["version"] == digest(row["raw"])
        assert ref["head"] == ledger.heads[ref["task_id"]] and ref["revision"] == ledger.revisions[ref["task_id"]]
        assert ref["rule_head"] == ledger.heads[ref["rule_id"]] and ref["rule_revision"] == ledger.revisions[ref["rule_id"]]
        assert ref == data["snapshot"]["nodes"][row["source"]]["ref"]
        counts["R_source_refs"] += 1
    elapsed["seed_ns"] += data.pop("seed_ns")
    counts["R_seed_measurements"] += data["seed_external"]
    for result in data["arms"].values():
        assert result["input_bytes"] == len(result["input"].encode())
        counts["R_arms"] += 1
        counts["R_input_bytes"] += result["input_bytes"]
        counts["R_reconstructed"] += result["cost"]["reconstructed"]
        counts["R_operations"] += result["cost"]["proof"].get("operations", 0)
        counts["R_reads"] += result["cost"]["proof"].get("reads", 0)
        result["cost"] = stable(result["cost"])
    # Тот же словарь имен для полей JSON и строк внутри wire, включая основания плана.
    names = {k.encode(): v.encode() for k, v in ledger.names.items() if v != "origin"}
    return re.sub(rb"(?<![0-9a-f])[0-9a-f]{32}(?:[0-9a-f]{32})?(?![0-9a-f])",
                  lambda match: names.get(match[0], match[0]), encode(data))


def steps(items, counts, elapsed):
    for step in items:
        proposal, cost = step["proposal"], step["cost"]
        assert digest(proposal) == step["sha256"]
        assert len(encode(proposal)) == cost["output_bytes"] <= 8192
        assert len(step["request"].encode()) == cost["input_bytes"]
        ns, peak = cost.pop("ns"), cost.pop("allocated_bytes")
        assert 0 <= ns <= 2_000_000_000 and 0 <= peak <= 8_388_608
        elapsed["worker_ns"] += ns
        elapsed["slowest_call_ns"] = max(elapsed["slowest_call_ns"], ns)
        elapsed["peak"] = max(elapsed["peak"], peak)
        elapsed.setdefault("allocations", []).append(peak)
        counts["max_answer"] = max(counts["max_answer"], cost["output_bytes"])
        counts["calls"] += 1
        counts.update(cost)


def pairs(row):
    for node in row["nodes"]:
        if node["fresh"]:
            yield node["fresh"]["pair"], True
        if node["acquired"]:
            yield node["acquired"], False


def history(data, counts, elapsed):
    unseal(data, "sha256")

    def verify(row, visible, ledger=None):
        assert row["read_hash"] == digest(visible) and row["anchor"] == (ledger.anchor if ledger else None)
        if row["anchor"]:
            row["anchor"] = ledger.names[row["anchor"]]
        assert row.pop("pid") > 0 and row.pop("ns") >= row.pop("runtime_ns") >= 0
        counts["H_questions"] += 1
        for node in row["nodes"]:
            steps(node["steps"], counts, elapsed)

    for row in data["common"]:
        verify(row, [])
    memberships = {}
    ranges = {"H0": [], "H4": range(20,24), "H12": range(12,24), "H24": range(24), "first12": range(12)}
    for name, delta in data["snapshots"].items():
        if name == "irrelevant":
            group = [(r["pair"], False) for rows in data["unrelated"] for r in rows]
        else:
            group = [(p, False) for i in ranges[name] for p, _ in pairs(data["common"][i])]
        ledger = Ledger(counts)
        ledger.pair_delta(delta, group, elapsed)
        memberships[name] = ([p for p, _ in group], ledger)
    for name, rows in data["shared"].items():
        window = name if name in memberships else "H0" if name == "H0_plan" else "H24"
        for row in rows:
            verify(row, *memberships[window])
    for name, rows in data["own"].items():
        ledger, visible = Ledger(counts), []
        for row in rows:
            verify(row, visible, ledger)
            if row["journal"]:
                added = list(pairs(row))
                ledger.pair_delta(row["journal"], added, elapsed)
                for pair, fresh in added:
                    if fresh:
                        visible = [h for h in visible if h["scope"]["source"] != pair["scope"]["source"]]
                    visible.append(pair)
    return encode(data)


def process(folder):
    result = read(folder / "result.json")
    assert result["pin"] == read(folder / "pin.json")["plan"] == digest(read(folder / "plan.json"))
    assert result["decision"] == read(folder / "decision.json")
    counts, elapsed, normalized = Counter(), Counter(), {}
    for i, unit in enumerate(result["units"]):
        assert i == unit["index"]
        for stage in ("block", "reader", "history"):
            path = folder / "records" / f"{stage}-{i:02}.json.gz"
            record = read(path)
            unseal(record, "checksum")
            assert (record["stage"], record["index"], record["pin"]) == (stage, i, result["pin"])
            assert unit["metrics"][stage] == dict(bytes=path.stat().st_size, sha256=sha(path.read_bytes()),
                                                  wall_ns=record["wall_ns"])
            elapsed["record_bytes"] += path.stat().st_size
            elapsed[stage + "_ns"] += record["wall_ns"]
            data = record["data"]
            if stage == "block":
                for row in data:
                    steps(row["steps"], counts, elapsed)
                    counts["block_trials"] += 1
                raw = encode(data)
            elif stage == "reader":
                raw = reader(data, counts, elapsed)
            else:
                raw = history(data, counts, elapsed)
            normalized[path.name] = sha(raw)
    assert set(normalized) == {p.name for p in (folder / "records").iterdir()} and len(normalized) == 24
    for k in ("identifiers", "clocks"):
        elapsed[k] = counts.pop(k)
    elapsed["records"] = {f"{stage}-{u['index']:02}": m for u in result["units"] for stage,m in u["metrics"].items()}
    return dict(raw=normalized, counts=dict(counts), result=digest(stable(result))), dict(elapsed)


def compare(work, split):
    left, right = FIXTURE / split, work / split
    assert sha((left / "result.json").read_bytes()) == RESULTS[split]
    for name in ("examples.json", "prereg.json", "pin.json", "plan.json", "inputs.json.gz", "decision.json"):
        assert (left / name).read_bytes() == (right / name).read_bytes(), name
    reference, a = process(left)
    clean, b = process(right)
    assert reference == clean, [k for k in clean["raw"] if reference["raw"][k] != clean["raw"][k]]
    differences = {}
    for key in ("databases", "allocations", "identifiers", "clocks"):
        pairs = list(zip(a.pop(key), b.pop(key), strict=True))
        differences[key] = dict(compared=len(pairs), different=sum(x != y for x,y in pairs))
        if key == "databases":
            differences[key].update(max_abs=max(abs(x-y) for x,y in pairs),
                                    page_aligned=all(not (x-y)%4096 for x,y in pairs))
    for name, (original, modified) in read(work / (split + "-head.json")).items():
        path = right / "records" / name
        assert sha(path.read_bytes()) == original and modified == path.stat().st_mtime_ns
    return dict(equal=clean, physical=differences, first_three_unchanged=True,
                reference=dict(a, result_sha256=sha((left / "result.json").read_bytes())),
                replay=dict(b, result_sha256=sha((right / "result.json").read_bytes())))


if __name__ == "__main__":
    work = Path(sys.argv[1]).resolve()
    plans = [read(work / key / "plan.json") for key in SALTS]
    for field in ("block", "history", "reader"):
        assert len({spec[field] for plan in plans for spec in plan["inputs"]}) == 16
    summary = {split: compare(work, split) for split in SALTS}
    save(work / "comparison.json", summary)
    for k, v in summary.items():
        print(k, v["equal"]["counts"])
