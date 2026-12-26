"""Исполнитель V. В этот процесс поступают только видимые события, запросы и действия."""

from collections import defaultdict
import json
from pathlib import Path
import sys
from time import perf_counter_ns as tick

from .full import Full
from .selection import choose, digest, key, pack
from ..sql import SearchIndex


def peak_rss():
    if sys.platform != "win32":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (field, ctypes.c_size_t) for field in
            ("peak", "working", "max_paged", "paged", "max_nonpaged", "nonpaged", "swap", "max_swap")]

    info = Counters()
    info.size = ctypes.sizeof(info)
    ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    if not ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(handle), ctypes.byref(info), info.size):
        raise ctypes.WinError()
    return info.peak


class Detached:
    """Изолированная проекция для слабых контролей: без возможности обновить рабочий индекс."""
    def __init__(self, events):
        self.by_id = {row["id"]: row for row in events}
        self.by_key = defaultdict(list)
        for event in events:
            self.by_key[key(event)].append(event)
        self.rows = 0

    def candidates(self, query):
        rows = self.by_key.get(key(query), [])
        self.rows += len(rows)
        return rows

    def read(self, ids):
        self.rows += len(ids)
        return [self.by_id[identifier] for identifier in ids]

    def metrics(self):
        return dict(rows=self.rows, queries=0, generation=0)


def select(index, query, variant, limits):
    if variant == "window":
        return list(index.by_id)[-limits[0]:]
    if variant in ("exact", "hybrid", "bm25"):
        return index.choose(query, variant, *limits)
    return choose(index, query, variant, *limits)


def answer(index, query, variant, limits):
    before = index.metrics()
    start = tick()
    ids = []
    cost = {}
    try:
        ids = select(index, query, variant, limits)
        chosen = tick()
        records = index.read(ids)
        fetched = tick()
        if [row["id"] for row in records] != ids:
            raise ValueError("ID or order mismatch")
        if not isinstance(ids, list):
            raise ValueError("missing selection")
        wire = pack(records)
        cost.update(choose_ns=chosen-start, read_ns=fetched-chosen, serialize_ns=tick()-fetched,
                    bytes=len(wire))
        answer = dict(status="ok" if ids else "abstain", records=records)
    except Exception as exc:
        # Не отбрасывать начатое назначение и не превращать ошибку в отказ.
        answer = dict(status="error", exception=type(exc).__name__, detail=str(exc)[:160])
    cost["elapsed_ns"] = tick()-start
    after = index.metrics()
    cost.update({k: after[k]-before[k] for k in ("rows", "queries")})
    return dict(result=answer, ids=ids, cost=cost, stable=after["generation"] == before["generation"])


def transition(index, query, variant, delta, original):
    ids = select(index, query, variant, [8, 4096])
    start = tick()
    index.withdraw(delta["id"])
    withdraw = tick() - start
    try:
        index.read(ids)
    except ValueError as exc:
        blocked = str(exc) in ("stale snapshot", "stale selection")
    else:
        blocked = False
    after = answer(index, query, variant, [8, 4096])
    start = tick()
    index.put(original)
    put = tick() - start
    return dict(ids=ids, blocked=blocked, after=after, withdraw_ns=withdraw, put_ns=put)


def run(job, path):
    reopening = job["mode"] == "restart"
    native = job["storage"] == "full"
    rows = None if reopening else json.loads((path / "events.json").read_bytes())
    db = path / (job["storage"] + ".db")
    profile = dict(peak_input_bytes=peak_rss())
    start = tick()
    with (Full(db, job["wheel"]) if native else SearchIndex(db)) as index:
        profile["open_ns"] = tick() - start
        if not reopening:
            start = tick()
            index.build(rows)
            profile.update(build_ns=tick()-start, built=index.metrics(), peak_build_bytes=peak_rss())
            del rows
        profile["index_bytes"] = sum(f.stat().st_size for f in path.glob(db.name + "*"))
        outputs = []
        if reopening:
            for query, variant in job["reads"]:
                outputs.append(answer(index, query, variant, [8, 4096]))
                outputs.append(answer(index, query, variant, [8, 4096]))
            profile.update(restored=digest(index.snapshot()), metrics=index.metrics())
        else:
            query = job["groups"][0]["query"]
            profile.update(plans=index.plans(query), before=digest(index.snapshot()))
            for group in job["groups"]:
                delta = group["delta"]
                if delta:
                    index.put(delta)
                detached = None
                for variant, limits in group["variants"]:
                    isolate = variant.startswith("no_") or variant == "window"
                    if isolate and detached is None:
                        # Полный снимок, не индекс истины. У вариантов нет записи.
                        detached = Detached(json.loads(pack(index.snapshot())))
                    output = answer(detached if isolate else index, group["query"], variant, limits)
                    outputs.append(output)
                del detached
                if delta:
                    index.put(dict(delta, active=True))
            profile["after"] = digest(index.snapshot())
            if native:
                audit = index.store.audit(diagnostics=True)
                profile["audit"] = {k: audit[k] for k in ("tasks", "events", "strict", "index_ready")}
            races = []
            for group in job["groups"]:
                delta = group["delta"]
                if delta:
                    for variant in (["shared"] if native else ["exact", "hybrid"]):
                        record = transition(index, group["query"], variant, delta, dict(delta, active=True))
                        races.append(dict(variant=variant, target=delta["id"], **record))
            profile["races"] = races
            linked = next(row for row in index.snapshot() if row["requires"])
            start = tick()
            index.put(dict(linked, requires=linked["requires"][1:]))
            profile.update(edge_change_ns=tick()-start, edge_id=linked["id"], edge=linked["requires"][0])
            index.put(linked)
            profile["restored"] = digest(index.snapshot())
            profile["metrics"] = index.metrics()
    profile["peak_bytes"] = peak_rss()
    return dict(outputs=outputs, profile=profile)


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    payload = json.loads(sys.stdin.buffer.read())
    sys.stdout.buffer.write(pack(run(payload, directory)))
