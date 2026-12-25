"""III. Непрерывные траектории, общий оплаченный журнал, независимые старты."""

import gzip
import json
import shutil
import sqlite3
import sys
import time
import tracemalloc
from hashlib import sha256
from pathlib import Path

from .judge import audit_iii
from .memory import Memory
from .memory_journal import canonical
from .trajectory_engine import digest, prepare, remember, run_step
from .trajectory_metrics import (BLOCKS, BRANCHES, CHECKPOINTS, SNAPSHOTS, STARTS,
                                 history, summarize)

SLOT_BYTES = 1024


def _peak_rss():
    if sys.platform == "win32":
        import ctypes

        class Counters(ctypes.Structure):
            _fields_ = [("size", ctypes.c_ulong), ("faults", ctypes.c_ulong),
                        ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t*7)]

        info = Counters()
        info.size = ctypes.sizeof(info)
        handle = ctypes.c_void_p(-1)  # текущий процесс
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(info), info.size):
            return info.peak
        return None
    if sys.platform in ("linux", "darwin"):
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return usage * (1024 if sys.platform == "linux" else 1)
    return None


def _index_bytes(memory):
    if memory.mode != "FULL":
        return None
    uri = (memory.path / "ledger.sqlite3").absolute().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    try:
        if not db.execute("SELECT sqlite_compileoption_used('ENABLE_DBSTAT_VTAB')").fetchone()[0]:
            return None
        return db.execute(
            "SELECT coalesce(sum(pgsize), 0) FROM dbstat "
            "WHERE name IN (SELECT name FROM sqlite_schema WHERE type='index')").fetchone()[0]
    finally:
        db.close()


def profile_point(memory, step, clock):
    start = time.perf_counter_ns()
    memory.flush()
    written = time.perf_counter_ns()
    memory.restart()
    restored = time.perf_counter_ns()
    audit = memory.audit()
    verified = time.perf_counter_ns()
    projection = canonical([memory.record(k) for k in memory.keys()])
    return dict(step=step, cumulative_ns=clock.copy(), flush_ns=written-start,
                restart_ns=restored-written, audit_ns=verified-restored,
                projection_bytes=len(projection), projection_hash=sha256(projection).hexdigest(),
                sqlite_index_bytes=_index_bytes(memory), process_peak_rss_bytes=_peak_rss(), audit=audit)


def _positive_slots(prefix, policy):
    """Маскируем полноразмерные блоки входа до построения индекса."""
    slots = {}
    for step, episode in enumerate(prefix, 1):
        checks = episode["checks"]
        if not checks or not checks[-1]["observation"]["value"]:
            continue
        raw = canonical(dict(step=step, task=episode["task"], checks=checks))
        if len(raw) > SLOT_BYTES:
            raise ValueError(f"III: positive slot overflow at step {step}")
        slots[step] = raw.ljust(SLOT_BYTES, b" ")

    original = b"".join(slots.values())
    payload = sum(len(slot.rstrip(b" ")) for slot in slots.values())
    drop = {"DROP_FACT": 1, "DROP_NOISE": 3}.get(policy)
    if drop is not None:
        if drop not in slots:
            raise ValueError("III: missing positive slot for removal")
        del slots[drop]
    elif policy == "LAST32":
        slots = {i: slot for i, slot in slots.items() if i > len(prefix)-32}
    elif policy == "COLD":
        slots.clear()
    retained = b"".join(slots.values())
    kept_payload = sum(len(slot.rstrip(b" ")) for slot in slots.values())
    receipt = dict(slot_bytes=SLOT_BYTES, drop_step=drop, source_bytes=len(original),
                   retained_bytes=len(retained), removed_bytes=len(original)-len(retained),
                   source_payload_bytes=payload, retained_payload_bytes=kept_payload,
                   removed_payload_bytes=payload-kept_payload,
                   source_sha256=sha256(original).hexdigest(),
                   retained_sha256=sha256(retained).hexdigest())
    return slots, receipt


def _rebuild(memory, prefix, policy):
    slots, receipt = _positive_slots(prefix, policy)
    for i, episode in enumerate(prefix, 1):
        # Отдельная лента прав не содержит измерений и не подвергается маске.
        event = {k: episode["task"][k] for k in ("id", "scope", "version", "event")}
        prepare(memory, event, episode["claim"])
        if i in slots:
            record = json.loads(slots[i])
            if record["step"] != i or record["task"]["id"] != event["id"]:
                raise ValueError("III: misaligned positive slot")
            remember(memory, record["task"], record["checks"])
    return receipt


def _ideal(prefix, task):
    # Полный независимый просмотр первичных измерений, без поискового индекса.
    for i in range(len(prefix)-1, -1, -1):
        item = prefix[i]
        t = item["task"]
        if t["scope"] != task["scope"] or t["version"] != task["version"]:
            continue
        if t["event"] in ("conflict", "false", "blocked"):
            break
        checks = item["checks"]
        if checks and checks[-1]["observation"]["value"]:
            metadata = {k: t[k] for k in ("scope", "version", "family", "domain", "id")}
            value = dict(task=t, measurement=checks[-1]["observation"],
                         prior=[c["observation"] for c in checks[:-1]])
            return dict(key="paid:" + t["id"], revision=i+1, kind="fact",
                        metadata=metadata, value=value, dependencies={})
    return None


def _snapshots(public, private, step, paid, prefix_audit, path, profile):
    frozen = canonical(history(paid))
    anchor = sha256(frozen).hexdigest()
    series = "snapshot:" + str(step)
    source = path / "COLLECT"
    frames = profile[series] = {}
    tasks = public["snapshots"][str(step)]
    states = private["snapshots"][str(step)]
    for branch in SNAPSHOTS:
        # Полный общий срез до применения фильтра каждой ветви.
        prefix = json.loads(frozen)
        if digest(prefix) != anchor:
            raise ValueError("III: unequal snapshot prefix")
        location = path / str(step) / branch
        mode = branch if branch in BRANCHES else "FULL"
        direct = branch in ("FULL", "NO_REUSE", "NO_COMPUTE", "NO_SEARCH", "IDEAL")
        started = time.perf_counter_ns()
        if direct:
            shutil.copytree(source, location)
        with Memory(location, mode, batch_size=32,
                    inference=branch not in ("NO_INFER", "NO_STORE")) as memory:
            positive = None if direct else _rebuild(memory, prefix, branch)
            before = memory.audit()
            if direct and before != prefix_audit:
                raise ValueError("III: Store copy has different heads")
            if branch == "RULES" and before["digest"] != prefix_audit["digest"]:
                raise ValueError("III: simple replay disagrees with Store")
            clock = {}
            frames[branch] = dict(restore_ns=time.perf_counter_ns()-started, audit=before,
                                  positive_history=positive, ns=clock)
            for i, (task, state) in enumerate(zip(tasks, states, strict=True), 1):
                ideal = _ideal(prefix, task) if branch == "IDEAL" else None
                row = run_step(memory, task, state, policy=branch, frozen=True,
                               ideal=ideal, clock=clock)
                yield dict(series=series, branch=branch, step=i, anchor=anchor, **row)
            if memory.audit() != before:
                raise ValueError("III: feedback contaminated a snapshot")
    fact = frames["DROP_FACT"]["positive_history"]
    noise = frames["DROP_NOISE"]["positive_history"]
    if (fact["source_sha256"] != noise["source_sha256"]
            or fact["removed_bytes"] != SLOT_BYTES or noise["removed_bytes"] != SLOT_BYTES
            or fact["retained_bytes"] != noise["retained_bytes"]):
        raise ValueError("III: unequal positive history removals")


def _starts(public, private, base, path, profile):
    # На каждом из трёх новых участков один и тот же исходный опыт до шага 417.
    prefix = history(base)
    anchor = digest(prefix)
    # Отдельные фоновые объекты открытой схемы, попарно разные без доступа к bit.
    controls = list(dict.fromkeys(t["task"]["scope"] for t in prefix[11:19]))
    for block, name in enumerate(BLOCKS):
        offset = 416 + 32*block
        series = "transfer:" + name
        frames = profile[series] = {}
        for branch in STARTS:
            location = path / name / branch
            donors = {}
            if branch != "COLD":
                shutil.copytree(path / "frozen416", location)
            with Memory(location, "FULL", batch_size=32) as memory:
                if branch == "COLD":
                    _rebuild(memory, prefix, "COLD")
                before = memory.audit()
                if branch != "COLD" and before != profile["source416"]:
                    raise ValueError("III: transfer start changed the paid source")
                clock = {}
                for i in range(32):
                    task = public["tasks"][offset+i]
                    state = private["tasks"][offset+i]
                    donor = None
                    if branch == "OTHER":
                        source = task["source"]
                        if source in controls:
                            raise ValueError("III: unrelated source overlaps donor")
                        if source not in donors:
                            donors[source] = controls[len(donors)]
                        donor = donors[source]
                    row = run_step(memory, task, state, policy=branch, donor=donor, clock=clock)
                    yield dict(series=series, branch=branch, step=i+1, donor=donor,
                               anchor=None if branch == "COLD" else anchor, **row)
                frames[branch] = dict(ns=clock, before=before, after=memory.audit())


def _stream(public, private, path, profile):
    primary = []
    for branch in (*BRANCHES, "COLLECT"):
        series = "prefix" if branch == "COLLECT" else "own"
        mode = "FULL" if branch == "COLLECT" else branch
        clock, points, rows = {}, [], []
        profile.setdefault(series, {})[branch] = points
        start = time.perf_counter_ns()
        with Memory(path / branch, mode=mode, batch_size=32) as memory:
            for i, (task, state) in enumerate(zip(public["tasks"], private["tasks"], strict=True), 1):
                observation = run_step(memory, task, state, policy=branch, clock=clock)
                row = dict(series=series, branch=branch, step=i, **observation)
                rows.append(row)
                yield row
                if i == 416 and branch == "FULL":
                    profile["source416"] = memory.audit()
                    shutil.copytree(memory.path, path / "frozen416")
                    primary = rows.copy()
                if i in CHECKPOINTS:
                    point = profile_point(memory, i, clock)
                    point["elapsed_ns"] = time.perf_counter_ns()-start
                    points.append(point)
                    if branch == "COLLECT":
                        yield from _snapshots(public, private, i, rows, point["audit"], path, profile)
    for left, right in zip(profile["own"]["FULL"], profile["own"]["RULES"], strict=True):
        if (left["projection_hash"] != right["projection_hash"]
                or left["audit"]["digest"] != right["audit"]["digest"]):
            raise ValueError("III: RULES and FULL have different logical histories")
    yield from _starts(public, private, primary, path, profile)


def run_project(public: dict, private: dict, work: Path) -> dict:
    """Запуск одного полного проекта. Рабочий подкаталог должен быть новым."""
    start, cpu = time.perf_counter_ns(), time.process_time_ns()
    audit = audit_iii(public, private)
    work = Path(work)
    path = work / "journals"
    path.mkdir(parents=True, exist_ok=False)
    profile = {}
    rows = []
    checksum = sha256()
    with (work / "decisions.jsonl.gz").open("xb") as file:
        with gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0, compresslevel=5) as stream:
            for item in _stream(public, private, path, profile):
                row = dict(project=public["project"], task=item["input"]["task"]["id"], **item)
                line = canonical(row) + b"\n"
                stream.write(line)
                checksum.update(line)
                rows.append(row)
    descriptor = dict(project=public["project"], family=public["family"], cadence=public["cadence"],
                      audit=audit, assignments=len(rows), public=digest(public),
                      private=digest(private), decisions=checksum.hexdigest())
    result = summarize(rows, descriptor)
    (work / "trajectory.json").write_bytes(canonical(descriptor) + b"\n")
    profile["resources"] = dict(
        elapsed_ns=time.perf_counter_ns()-start, cpu_ns=time.process_time_ns()-cpu,
        journal_bytes=sum(p.stat().st_size for p in path.rglob("*") if p.is_file()),
        log_bytes=(work / "decisions.jsonl.gz").stat().st_size,
        process_peak_rss_bytes=_peak_rss(),
        peak_python_bytes=tracemalloc.get_traced_memory()[1] if tracemalloc.is_tracing() else None,
        tokens=None, truncated=0, external_requests=0,
        input_bytes=sum(r["input_bytes"] for r in rows),
    )
    (work / "profile.json").write_bytes(canonical(profile) + b"\n")
    return result
