"""Размер истории, цена построения первой страницы и SQL за одно чтение."""
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

wheel, kit, version = sys.argv[1:]
sys.path[:0] = [wheel, str(Path(kit) / "tools")]
import continuum_next as cn
from continuum_next.ledger import Ledger
from continuum_next.planning import recommend
from check_272 import TARGET, reading, evidence, start, plan


assert cn.__version__ == version and str(cn.__file__).startswith(wheel)
foreign = dict(TARGET, conditions="stage")


def groups(count):
    for offset in range(0, count, 16):
        events = []
        for i in range(offset, min(offset + 16, count)):
            events.extend(reading(i, True, TARGET, "scan.b"))
            events.append(evidence(f"-{i}", False, foreign))
        yield events


def options(key, old):
    bindings = [dict(task_id=task, experiment="scan.b", method="probe", hit=["yes"], miss=["no"])
                for task in (key, old)]
    policy = dict(workspace="lab", task_id=key, scope="service", **TARGET, bindings=bindings)
    return dict(policy=policy, objective="note_rank", **TARGET)


def build(name, count):
    db = Ledger()
    claims = [dict(kind="claim", id=h, text=h, scope="service") for h in ("a", "b")]
    db.publish(claims + [plan("scan.a", TARGET, 1), plan("scan.b", TARGET)], "writer", 2)
    revision = 2
    for rows in groups(count):
        revision += 1
        db.publish(rows, "writer", revision)
    return db.packet(dict(id=name, workspace="lab", version="v2", head="test", revision=revision))


def validate(row, count):
    if version == "2.7.2":
        assert row["recommended"] == "scan.b" and row["ranked"][0]["sources"] == count
    else:
        assert row["reason"] == "conflicting_evidence" and not row["recommended"]


def measure(count):
    now, past = build("now", 0), build("past", count)
    def ask():
        return recommend(now, history=[past], **options("now", "past"))
    times = []
    for _ in range(3):
        t0 = perf_counter()
        answer = ask()
        times.append(round(1000 * (perf_counter() - t0), 3))
        validate(answer, count)
    calls = Counter()
    def trace(frame, event, arg):
        if event == "call" and frame.f_code.co_name in (
                "observation_target", "_measurement_issue", "_separate_signs", "evaluate", "project"):
            calls[frame.f_code.co_name] += 1
    sys.setprofile(trace)
    try:
        validate(ask(), count)
    finally:
        sys.setprofile(None)
    if version == "2.7.2":
        assert calls["_separate_signs"] == 1 and calls["_measurement_issue"] == count
        assert calls["observation_target"] == 4 * count
    return dict(attempts=count, opposite=count, ms=times, median_ms=median(times), calls=calls)


def sql(count):
    with TemporaryDirectory() as work:
        trace = []
        class Instrumented(cn.Store):
            @contextmanager
            def _tx(self, **kwargs):
                with super()._tx(**kwargs) as conn:
                    conn.set_trace_callback(lambda q: trace.append(q.split()[0].upper()))
                    yield conn
        db = Instrumented(Path(work) / "journal.db", actor="writer", strict=True)
        key, old = start(db, "now"), start(db, "past")
        for revision, entries in enumerate(groups(count), 3):
            db.checkpoint_task(old, "Compare", "Report", expected_revision=revision, release=False, entries=entries)
        trace.clear()
        validate(db.recommend(key, **options(key, old)), count)
        return Counter(trace)


if __name__ == "__main__":
    counts = {n: sql(n) for n in (1, 128)}
    assert counts[1]["SELECT"] > 0 and counts[1] == counts[128], counts
    print(json.dumps(dict(version=version, sql=counts, sizes=[measure(n) for n in (256, 1024, 4096)])))
