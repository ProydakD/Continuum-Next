"""Only local disposable journals. python -I -S -B -X utf8 scaling.py TREE"""
from collections import Counter
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

root = Path(sys.argv[1]).resolve(strict=True)
sys.path.insert(0, str(root))
from continuum_next import __version__, Store
from continuum_next import applicability, planning, planning_history
from continuum_next.ledger import Ledger, canonical

TARGET = {"version": "v2", "conditions": "bench"}


def designs():
    return [dict(kind="claim", id=h, text=h, scope="scope") for h in ("a", "b")] + [
        dict(kind="experiment", id="scan." + key, text=key, hypotheses=["a", "b"], cost=cost,
             outcomes=[dict(id="yes", excludes=[other]), dict(id="no", excludes=[key])],
             seconds=1, risk=0, **TARGET) for cost, (key, other) in enumerate([("a", "b"), ("b", "a")], 1)]


def batches(n):
    rows = []
    for i in range(n):
        sample = dict(kind="evidence", id=f"s{i}", text="B", source=f"source{i}", claim="b", stance="supports",
                      version="meter", conditions="bench", project_version="v2")
        rows.extend([sample,
                     dict(kind="attempt", id=f"trial{i}", text="B", experiment="scan.b", status="observed",
                          source=sample["source"], hypotheses=["a", "b"], cost=2, seconds=1, evidence_id=sample["id"],
                          result="yes", outcome="yes", retry_when="next", **TARGET),
                     dict(sample, id=f"x{i}", source=f"stage{i}", stance="contradicts", conditions="stage")])
        if len(rows) == 48:
            yield rows
            rows = []
    if rows:
        yield rows


def policy(current, donor):
    return dict(workspace="lab", task_id=current, scope="scope", **TARGET, bindings=[
        dict(task_id=key, experiment="scan.b", method="probe", hit=["yes"], miss=["no"]) for key in (current, donor)])


def packet(key, n):
    ledger = Ledger()
    ledger.publish(designs(), "tester", 2)
    rev = 2
    for rev, rows in enumerate(batches(n), 3):
        ledger.publish(rows, "tester", rev)
    return ledger.packet(dict(workspace="lab", id=key, version="v2", revision=rev, head="sample"))


def duration(fn, repeat=5):
    samples = []
    for i in range(repeat + 1):
        start = time.perf_counter_ns()
        fn()
        if i:
            samples.append(round((time.perf_counter_ns() - start) / 1e6, 3))
    return dict(median_ms=statistics.median(samples), sample_ms=samples)


def profile(n):
    current, donor = packet("now", 0), packet("past", n)
    mapping = policy("now", "past")
    def project():
        return planning_history.project([current, donor], mapping, "v2", "bench", [], [])
    def recommend():
        return planning.recommend(current, policy=mapping, history=[donor], objective="note_rank", **TARGET)
    answer = recommend()
    assert answer["totals"]["observations"] == n
    assert len(canonical(answer).encode()) <= 24576
    projection = duration(project)
    full = duration(recommend)
    with patch.object(applicability, "observation_target", wraps=applicability.observation_target) as tracked:
        details = project()
        calls = tracked.call_count
    used = sum(row["used"] for row in details[2])
    if __version__ == "2.7.2":
        assert used == n and answer["recommended"] == "scan.b" and calls <= 4 * n
    else:
        assert not used and answer["reason"] == "conflicting_evidence"
    return dict(attempts=n, facts=2*n, total_records=3*n+8, counted=used, observation_target_calls=calls,
                projection=projection, recommend=full, page_bytes=len(canonical(answer).encode()))


def sql(n):
    with tempfile.TemporaryDirectory() as work:
        db = Store(Path(work) / "probe.db", actor="tester", strict=True)
        def new(name):
            key = db.create_task(name, "Check", "Measure", version="v2")["id"]
            db.claim_task(key, expected_revision=1)
            db.checkpoint_task(key, "Measure", "Plans", expected_revision=2, release=False, entries=designs())
            return key
        now, past = new("now"), new("past")
        for rev, rows in enumerate(batches(n), 3):
            db.checkpoint_task(past, "Measure", "Read", expected_revision=rev, release=False, entries=rows)
        tally = Counter()
        connect = db._connect
        def trace(**kwargs):
            conn = connect(**kwargs)
            conn.set_trace_callback(lambda q: tally.update([q.split()[0].upper()]))
            return conn
        db._connect = trace
        start = time.perf_counter_ns()
        a = db.recommend(now, policy=policy(now, past), objective="note_rank", **TARGET)
        elapsed = round((time.perf_counter_ns() - start) / 1e6, 3)
        assert a["totals"]["observations"] == n
        return dict(attempts=n, queries=tally, ms=elapsed)


print(json.dumps(dict(version=__version__, python=sys.version, clock="perf_counter_ns", warmup=1,
                      projections=[profile(n) for n in (500, 2000, 8000)],
                      sqlite=[sql(n) for n in (8, 64, 256)]), indent=2))
