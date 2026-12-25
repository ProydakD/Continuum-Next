"""III: два независимых Journal/1 на каждое зеркало. Только локальные вызовы."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .forms import compact, derive
from .plans import digest, file_hash, ordered, read_lines, save, validate_blocks


def adapter(name):
    root = __package__.rpartition(".")[0]
    return import_module(f"{root}.{name}" if root else name).Journal


def events(history):
    for row in history:
        yield dict(op="put", id=row["id"], key=row["input"], scope=row["scope"],
                   version=row["version"], conditions="reading", source=row["id"],
                   source_version=row["version"], payload=dict(value=row["value"]))
        if not row["active"]:
            yield dict(op="withdraw", id="w:" + row["id"], target=row["id"], reason="withdrawn")


def recover(record):
    event = record["event"]
    return dict(id=event["id"], input=event["key"], scope=event["scope"],
                version=event["version"], value=event["payload"]["value"],
                active=record["withdrawn"] is None)


def replay(view, journal_type, directory):
    changes = list(events(view["history"]))
    start = perf_counter_ns()
    with TemporaryDirectory(dir=directory) as work:
        with journal_type(str(Path(work) / "journal.db")) as journal:
            batch = hasattr(journal, "apply_history")
            writes = (journal.apply_history(changes) if batch
                      else [journal.apply(event) for event in changes])
            if writes != [dict(rev=i, repeated=False) for i in range(1, len(changes) + 1)]:
                raise ValueError("unconfirmed Journal/1 prefix")
            history = journal.query({"op": "history"})
            selection = journal.query(dict(op="select", scope=view["scope"], version=view["version"],
                                           keys=view["inputs"], conditions="reading", at=len(changes)))
            native = journal.metrics() if hasattr(journal, "metrics") else None
    timing = dict(total_ns=perf_counter_ns() - start, batch=batch, native=native)
    if history["rev"] != len(changes) or selection["rev"] != history["rev"]:
        raise ValueError("stale revision")
    rows = [recover(r) for r in history["rows"]]
    if [r["key"] for r in selection["rows"]] != view["inputs"]:
        raise ValueError("selection order")
    basis = {(ref["id"], ref["rev"]) for group in selection["rows"]
             if group["action"] == "use" for ref in group["basis"]}
    chosen = [recover(r) for r in history["rows"] if (r["event"]["id"], r["rev"]) in basis]
    rule = derive(dict(view, history=chosen))
    projection = dict(history=rows, revision=history["rev"], rule=rule)
    return dict(projection=projection, select=selection, history_sha256=digest(history)), timing


def compare(task):
    identity, view, destination = task
    left, sql_time = replay(view, adapter("sql"), destination)
    right, full_time = replay(view, adapter("memory"), destination)
    if left != right or right["projection"]["history"] != view["history"] or (
            right["projection"]["rule"] != derive(view)):
        save(destination / (digest(identity) + ".difference.json"),
             [dict(**identity, sql=left, full=right)])
        raise ValueError(f"unmatched histories for {identity}")
    return (dict(**identity, input_sha256=digest(view), sql=left, full=right),
            dict(**identity, sql=sql_time, full=full_time))


def environment():
    import continuum_next
    core = Path(continuum_next.__file__).parent
    versions = {"core": continuum_next.__version__,
                "core_py": digest({p.relative_to(core).as_posix(): file_hash(p)
                                   for p in core.rglob("*.py")})}
    for name in ("memory", "sql"):
        module = import_module(adapter(name).__module__)
        root = Path(module.__file__).parent
        versions[name] = {p.name: file_hash(p) for p in root.glob("*.py")
                          if p.name in ("__init__.py", "journal.py", "storage.py", "history.py")}
    return versions


def prepare(source, destination, workers):
    rows = list(read_lines(source))
    blocks = validate_blocks(rows)
    versions = environment()
    destination.mkdir(parents=True, exist_ok=False)
    jobs = ((identity, view, destination) for identity, view in ordered(rows))
    mirrors = destination / "comparison.jsonl"
    timings = destination / "timings.jsonl"
    with ProcessPoolExecutor(max_workers=workers) as pool, mirrors.open("xb") as results, timings.open("xb") as costs:
        for item, timing in pool.map(compare, jobs):
            results.write((compact(item) + "\n").encode())
            costs.write((compact(timing) + "\n").encode())
    if versions != environment():
        raise ValueError("journal implementation changed during preparation")
    manifest = dict(source_sha256=file_hash(source), scripts=versions, blocks=blocks,
                    builder=file_hash(Path(__file__)), workers=workers, equal_mirrors=2 * len(rows),
                    comparison_sha256=file_hash(mirrors), timings_sha256=file_hash(timings))
    save(destination / "manifest.json", [manifest])
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    print(compact(prepare(args.source, args.destination, args.workers)))
