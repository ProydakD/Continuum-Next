"""Один процесс и одно непрерывное открытие, без эталона и чужих ответов."""

from pathlib import Path
import json
import os
import sqlite3
import sys
import time
from time import perf_counter_ns as clock

from .prototype import NATIVE
from .streams import canonical
from ..memory import load_store
from ..sql import Journal as SQL


def peak_bytes():
    if os.name == "nt":
        import ctypes as c
        class Memory(c.Structure):
            _fields_ = [("cb", c.c_uint32), ("faults", c.c_uint32), ("peak", c.c_size_t),
                        ("other", c.c_size_t * 7)]
        buf = Memory()
        buf.cb = c.sizeof(buf)
        if c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(buf), buf.cb):
            return buf.peak
        return None
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def cpu_sample():
    if os.name == "nt":
        import ctypes as c
        counters = [c.c_ulonglong() for _ in range(3)]
        if c.windll.kernel32.GetSystemTimes(*(c.byref(x) for x in counters)):
            idle, kernel, user = (x.value for x in counters)
            return dict(idle_100ns=idle, total_100ns=kernel + user)
    if hasattr(os, "getloadavg"):
        return dict(load1=os.getloadavg()[0])
    return None


def sizes(path):
    out = {}
    for kind, suffix in (("db", ""), ("wal", "-wal"), ("shm", "-shm")):
        try:
            out[kind] = Path(str(path) + suffix).stat().st_size
        except FileNotFoundError:
            out[kind] = 0
    return out


def segment(path, arm, wheel, commands, bound_ns, profile):
    events = []
    error = None
    before_load = cpu_sample()
    before_cpu = time.process_time_ns()
    start = clock()
    if arm in NATIVE:
        journal = NATIVE[arm](path, wheel=wheel)
    else:
        journal = SQL(path, cache_size=0 if arm == "SQL_no_LRU" else 128)
    opened = clock()
    io = 0
    try:
        for command in commands:
            if bound_ns and clock() - start > bound_ns:
                error = "calibration time limit"
                break
            if profile:
                profile.reset()
            op = command["op"]
            call = journal.apply if op in ("put", "withdraw") else journal.query
            mark = clock()
            answer = call(command)
            end = clock()
            details = profile.snapshot() if profile else None
            events.append([mark, end, answer, details])
        t = clock()
        before_close = sizes(path)
        conn = journal._reader if arm in NATIVE else journal.db
        policy = {k: conn.execute("PRAGMA " + k).fetchone()[0] for k in (
            "journal_mode", "synchronous", "page_size", "wal_autocheckpoint")}
        stats = None if arm in NATIVE else journal.cache_info()
        io = clock() - t
    except Exception as exc:
        error = type(exc).__name__ + ": " + str(exc)
        before_close, policy, stats = None, None, None
    finally:
        closing = clock()
        journal.close()
        done = clock()
    return dict(pid=os.getpid(), start=start, opened=opened, closing=closing, done=done,
                instrument_ns=io, cpu_ns=time.process_time_ns() - before_cpu, peak_bytes=peak_bytes(),
                load_before=before_load, load_after=cpu_sample(),
                sizes=before_close, after_close=sizes(path), policy=policy, events=events, error=error,
                metrics=journal.metrics() if arm in NATIVE else stats)


def main():
    reading = clock()
    job = json.load(sys.stdin)
    decoded = clock()
    wheel = job.get("wheel")
    if job["arm"] in NATIVE:
        load_store(wheel)
    probe = None
    if job.get("profile"):
        from .profile import Probe
        probe = Probe(load_store(wheel))
    ready = clock()
    result = segment(Path(job["path"]), job["arm"], wheel, job["commands"], job["bound_ns"], probe)
    sys.stdout.buffer.write(canonical(dict(result, reading=reading, decoded=decoded, ready=ready,
                                          sqlite=sqlite3.sqlite_version)))


if __name__ == "__main__":
    main()
