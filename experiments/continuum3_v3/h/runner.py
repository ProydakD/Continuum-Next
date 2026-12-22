"""Накопление, независимые клоны и автономная проверка протокола H."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..codec import CORE, HERE, ROOT, digest, file_hash, require, wire
from ..participant import worker
from . import journal
from .metrics import summary
from .projects import project
from .reader import NONE, OWN, SHARED, WINDOWS, routing, snapshot
from .trial import fixed_pair, question


def _validate(spec, planner):
    require(planner in ("public", "p1", "p2"), "unknown H planner")
    require(wire(project(spec["seed"], transfer=spec["transfer"])) == wire(spec), "H project drift")


def _manifest(spec, planner):
    require(digest({p.name: file_hash(p) for p in (ROOT / "continuum_next").glob("*.py")}) == CORE,
            "H core drift")
    paths = ["public.py", "CONTRACT.md", "codec.py", "policies.py", "worker.py", "participant.py",
             "g/generator.py", "m/adapter.py", "o/oracle.py"]
    if planner != "public":
        paths.append(f"{planner}/solution.py")
    for folder in ("e", "h"):
        paths += [p.relative_to(HERE).as_posix() for p in sorted((HERE / folder).glob("*.py"))
                  if not p.name.startswith("test_")]
    return dict(schema="continuum.transfer/3.H1", seed=spec["seed"], transfer=spec["transfer"],
                spec_sha256=digest(spec), planner=planner, core=CORE,
                files={name: file_hash(HERE / name) for name in paths})


def _live(q, pairs, mode, planner, anchor, start):
    author = planner if routing(mode, planner, "choose").startswith("plugin") else None
    with worker(author) as call:
        row = question(q, pairs, mode, planner, call=call)
        row["pid"] = call.pid
    row.update(anchor=anchor, journal=None, ns=perf_counter_ns() - start)
    return row


def _replay(q, pairs, mode, planner, anchor, row, delta=None):
    require(type(row["pid"]) is int and row["pid"] > 0
            and type(row["ns"]) is int and type(row["runtime_ns"]) is int
            and row["ns"] >= row["runtime_ns"] >= 0, "H process metadata")
    expected = question(q, pairs, mode, planner, replay=row)
    expected.update(anchor=anchor, journal=delta, ns=row["ns"], pid=row["pid"])
    require(wire(expected) == wire(row), "H trial drift")


def _prefix(spec, planner, cache):
    result = []
    for q in spec["questions"][:24]:
        name = f"common-{q['number']}"
        saved = cache.get(name)
        if saved:
            row = saved["record"]
            _replay(q, [], NONE, planner, None, row)
        else:
            row = _live(q, [], NONE, planner, None, perf_counter_ns())
            cache.put(name, row)
        result.append(row)
    return result


def _groups(common, unrelated, window):
    if window == "irrelevant":
        return [r["pair"] for group in unrelated for r in group]
    return [pair for i in WINDOWS[window] for pair in journal.new_pairs(common[i])]


def _shared(spec, planner, common, unrelated, cache, root):
    snapshots, stores, memberships = {}, {}, {}
    for window in WINDOWS:
        path = root / (window + ".sqlite3")
        key = "snapshot-" + window
        saved = cache.get(key)
        pairs = _groups(common, unrelated, window)
        if saved:
            delta = saved["record"]
            journal.verify_delta(delta, pairs)
            store = cache.restore(saved, path, delta["receipt"]["audit"]["anchor"])
        else:
            store = journal.create(path)
            delta = journal.append(store, pairs)
            cache.put(key, delta, store)
        snapshots[window], stores[window], memberships[window] = delta, store, pairs
    rows = {}
    for name, mode in SHARED.items():
        window = snapshot(name)
        delta = snapshots[window]
        anchor = delta["receipt"]["audit"]["anchor"]
        rows[name] = []
        for q in spec["questions"][24:]:
            key = f"shared-{name}-{q['number']}"
            saved = cache.get(key)
            if saved:
                row = saved["record"]
                _replay(q, memberships[window], mode, planner, anchor, row)
            else:
                start = perf_counter_ns()
                clone = journal.fork(stores[window], root / (key + ".sqlite3"), anchor)
                pairs = journal.read(clone, delta["refs"], anchor)
                require(wire(pairs) == wire(memberships[window]), "H clone membership drift")
                row = _live(q, pairs, mode, planner, anchor, start)
                clone.audit(anchor=anchor)
                cache.put(key, row)
            rows[name].append(row)
        stores[window].audit(anchor=anchor)
    return snapshots, rows


def _own(spec, planner, name, mode, cache, root):
    rows, pairs, refs, events = [], [], [], []
    reopened = set()
    path = root / ("own-" + name + ".sqlite3")
    store = previous = None
    track = mode.view != "none"
    anchor = None
    started = False
    for q in spec["questions"]:
        key = f"own-{name}-{q['number']}"
        saved = cache.get(key)
        if saved:
            require(not started, "gap in H checkpoints")
            row = saved["record"]
            _replay(q, journal.active(pairs, reopened), mode, planner, anchor, row,
                    row["journal"] if track else None)
            previous = saved
        else:
            started = True
            start = perf_counter_ns()
            visible = []
            if track:
                if store is None:
                    store = cache.restore(previous, path, anchor) if previous else journal.create(path)
                visible = journal.read(store, refs, anchor, active_only=True)
                require(wire(visible) == wire(journal.active(pairs, reopened)), "H autonomous history drift")
            row = _live(q, visible, mode, planner, anchor, start)
            if track:
                row["journal"] = journal.append(store, journal.new_pairs(row), events, renewed=journal.resets(row))
                row["ns"] = perf_counter_ns() - start
            cache.put(key, row, store)
        if track:
            delta = row["journal"]
            added = journal.new_pairs(row)
            events = journal.verify_delta(delta, added, events, renewed=journal.resets(row))
            refs.extend(delta["refs"])
            pairs.extend(added)
            reopened.update(journal.resets(row))
            anchor = delta["receipt"]["audit"]["anchor"]
        rows.append(row)
    return rows


def run(spec, planner="public", *, checkpoint_dir=None):
    """Запуск одного проекта. Каталог возобновления уникален для проекта и планировщика."""
    _validate(spec, planner)
    manifest = _manifest(spec, planner)
    cache = journal.Checkpoints(checkpoint_dir, manifest)
    with TemporaryDirectory(prefix="continuum-h-") as tmp:
        root = Path(tmp)
        common = _prefix(spec, planner, cache)
        unrelated = [[fixed_pair(n) for n in group] for group in spec["unrelated"]]
        snapshots, shared = _shared(spec, planner, common, unrelated, cache, root)
        own = {name: _own(spec, planner, name, mode, cache, root) for name, mode in OWN.items()}
    result = dict(**manifest, common=common, unrelated=unrelated, snapshots=snapshots, shared=shared, own=own)
    result["sha256"] = digest(result)
    return result


def audit(spec, result):
    """Проверка всех входов, измерений, действий, счетов и якорей без перезапуска участника."""
    planner = result["planner"]
    _validate(spec, planner)
    require(digest({k: v for k, v in result.items() if k != "sha256"}) == result["sha256"],
            "H record checksum")
    manifest = _manifest(spec, planner)
    require(set(result) == {*manifest, "common", "unrelated", "snapshots", "shared", "own", "sha256"}
            and wire(manifest) == wire({k: result[k] for k in manifest}), "H manifest drift")
    require(result["snapshots"].keys() == WINDOWS.keys() and result["shared"].keys() == SHARED.keys()
            and result["own"].keys() == OWN.keys(), "missing or extra H branch")
    questions = spec["questions"]
    for q, row in zip(questions[:24], result["common"], strict=True):
        _replay(q, [], NONE, planner, None, row)
    unrelated = [[fixed_pair(n) for n in group] for group in spec["unrelated"]]
    require(wire(unrelated) == wire(result["unrelated"]), "H irrelevant control mismatch")
    memberships = {}
    for window, delta in result["snapshots"].items():
        pairs = _groups(result["common"], unrelated, window)
        journal.verify_delta(delta, pairs)
        memberships[window] = pairs
    for name, mode in SHARED.items():
        window = snapshot(name)
        anchor = result["snapshots"][window]["receipt"]["audit"]["anchor"]
        for q, row in zip(questions[24:], result["shared"][name], strict=True):
            _replay(q, memberships[window], mode, planner, anchor, row)
    for name, mode in OWN.items():
        pairs, events, anchor = [], [], None
        reopened = set()
        for q, row in zip(questions, result["own"][name], strict=True):
            delta = row["journal"] if mode.view != "none" else None
            _replay(q, journal.active(pairs, reopened), mode, planner, anchor, row, delta)
            if mode.view != "none":
                added = journal.new_pairs(row)
                events = journal.verify_delta(delta, added, events, renewed=journal.resets(row))
                pairs.extend(added)
                reopened.update(journal.resets(row))
                anchor = delta["receipt"]["audit"]["anchor"]
    return summary(result)
