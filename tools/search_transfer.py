"""Один измеритель для двух снимков. Запускать из корня проверяемого исходного кода."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter_ns


def measure(store, panel: dict) -> dict:
    by_task = {}
    for document in panel["documents"]:
        task = store.create_task(document["title"], document["objective"], document["next_step"])
        by_task[task["id"]] = document["id"]
    if len(set(by_task.values())) != len(panel["documents"]):
        raise ValueError("duplicate document id")
    before = store.audit()
    rows, timings = [], []
    for number, item in enumerate(panel["queries"]):
        expected = item["target"]
        if expected is not None and expected not in by_task.values():
            raise ValueError(f"unknown document: {number}")
        args = dict(query=item["text"], limit=5, max_bytes=24576, semantic=True)
        start = perf_counter_ns()
        indexed = store.context(**args)
        timings.append((perf_counter_ns() - start) / 1e6)
        if indexed != store.context(**args, full_scan=True):
            raise ValueError(f"index mismatch: {number}")
        ids = [by_task[m["task_id"]] for m in indexed["matches"]]
        rank = ids.index(expected) + 1 if expected in ids else None
        rows.append(dict(index=number, family=item["family"], positive=expected is not None, rank=rank,
                         first=ids[0] if ids else None))
    if store.audit() != before:
        raise ValueError("search changed audit")
    ranks = [r["rank"] for r in rows if r["positive"]]
    if not ranks:
        raise ValueError("no positive queries")
    return dict(documents=len(by_task), queries=len(rows), positives=len(ranks),
                hits_at_1=ranks.count(1), hits_at_5=sum(bool(n) for n in ranks),
                mrr_at_5=round(sum(1 / n for n in ranks if n) / len(ranks), 6),
                false_positives=sum(not r["positive"] and r["first"] is not None for r in rows),
                median_index_ms=round(median(timings), 3),
                p95_index_ms=round(sorted(timings)[ceil(.95 * len(timings)) - 1], 3),
                rows=rows)


def stale_control(store) -> None:
    key = store.create_task("QuartzMarker", "Work", "Next", version="v1")["id"]
    store.claim_task(key, expected_revision=1)
    store.checkpoint_task(key, "Next", "Done", expected_revision=2, release=False, entries=[
        dict(kind="claim", id="a", text="HiddenValue"),
        dict(kind="evidence", id="e", claim="a", text="HiddenBasis", source="fixture",
             conditions="lab", version="old", stance="supports")])
    store.verify_source(key, "e", expected_revision=3, conditions="lab", version="new", reason="changed")
    packet = store.context("QuartzMarker", for_use=True, semantic=True)
    row = packet["matches"][0]["claims"][0]
    if row["action"] != "recheck" or "Hidden" in json.dumps(packet):
        raise ValueError("warning lost")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    raw = args.panel.read_bytes()
    digest = sha256(raw).hexdigest()
    if digest != args.sha256.lower():
        raise ValueError("panel hash mismatch")
    sys.path.insert(0, str(Path.cwd()))
    import continuum_next
    if Path(continuum_next.__file__).resolve().parent != Path.cwd().resolve() / "continuum_next":
        raise RuntimeError("run in the repository under test")
    with tempfile.TemporaryDirectory() as work:
        stale_control(continuum_next.Store(Path(work) / "control.db"))
        result = measure(continuum_next.Store(Path(work) / "panel.db"),
                         json.loads(raw.decode("utf-8-sig")))
        print(json.dumps(dict(sha256=digest, stale_control="recheck", **result), sort_keys=True))


if __name__ == "__main__":
    main()
