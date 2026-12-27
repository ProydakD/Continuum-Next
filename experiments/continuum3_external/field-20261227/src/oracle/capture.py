"""Изолированное исполнение эталона; вывод только в новую директорию."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from hashlib import sha256
from collections import defaultdict

from .snapshots import digest, wire, values, key_b, key_c, graph_c, clients


def write(folder, name, data):
    path = folder / (name + ".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as out:
        for record in data:
            out.write(wire(record) + "\n")


def identity(record):
    return {key: record[key] for key in ("family", "event", "split", "role")}


def capture(source, records, root):
    raw = root / "raw/oracle" / records[0]["split"]
    rows = root / "corpus/oracle" / records[0]["split"]
    output, evidence = defaultdict(list), {}
    start = time.perf_counter_ns()
    raw.mkdir(parents=True, exist_ok=True)
    log = raw / "executions.jsonl"
    with log.open("x", encoding="utf-8", newline="\n") as journal:
        for purpose, sides in [("primary", ["before", "after"]), ("replica", ["after", "before"]),
                               ("public_probe", ["after"])]:
            source.reset()
            for record in (reversed(records) if purpose == "replica" else records):
                meta = identity(record)
                event_key = record["family"], record["event"]
                for side in sides:
                    tick = time.perf_counter_ns()
                    row = dict(**meta, purpose=purpose, side=side, record_sha256=digest(record))
                    try:
                        result = source.observe(record, side)
                        row["duration_ns"] = time.perf_counter_ns() - tick
                        values(result)
                        if purpose != "public_probe":
                            row["clients"] = clients(result)
                            if purpose == "replica" and wire(row["clients"]) != wire(clients(evidence[event_key][side])):
                                raise ValueError("нестабильный клиент")
                        row.update(status="ok", value=result, sha256=digest(result))
                        if purpose == "primary":
                            evidence.setdefault(event_key, {})[side] = result
                        elif wire(result) != wire(evidence[event_key][side]):
                            raise ValueError("нестабильный наблюдаемый ответ")
                        if purpose == "public_probe":
                            evidence[event_key][purpose] = result
                    except Exception as error:
                        row.update(status="error", error=type(error).__name__)
                        raise
                    finally:
                        journal.write(wire(row) + "\n")
                        journal.flush()
    source.reset()

    for record in records:
        meta = identity(record)
        observed = evidence[record["family"], record["event"]]
        before, after = observed["before"], observed["after"]
        g = graph_c(record, before, after)
        output["c_graphs"].append(dict(**meta, **g))
        output["c_key"].append(dict(**meta, **key_c(**g)))
        output["b_key"].append(dict(**meta, **key_b(before, after)))
    for name, data in output.items():
        write(rows, name, data)
    write(raw, "capture", [dict(elapsed_ns=time.perf_counter_ns()-start, events=len(records),
                                log_sha256=sha256(log.read_bytes()).hexdigest())])
    return evidence


def validate(records, split):
    seen = set()
    for rec in records:
        code = rec["family"], rec["event"]
        if code in seen or rec["split"] != split or rec["old_sha"] == rec["new_sha"]:
            raise ValueError("повтор, неверное разделение или один SHA")
        if type(rec["target_index"]) is not int or rec["target_index"] not in range(8):
            raise ValueError("неизвестная цель")
        if len(rec["inputs"]) != 4:
            raise ValueError("неполный блок входов")
        seen.add(code)
    if not seen:
        raise ValueError("нет заданий")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=["dev", "heldout"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--store-root", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.store_root.resolve()))
    import continuum_next
    from src.sources import provider

    if (Path(continuum_next.__file__).resolve().parents[1] != args.store_root.resolve()
            or continuum_next.__version__ != "2.7.4"):
        raise RuntimeError("нужна указанная копия исходников Store 2.7.4")
    records = provider.events(args.split)
    validate(records, args.split)
    evidence = capture(provider, records, args.output)
    from .journal import write_a
    write_a(records, evidence, args.output)
    print(f"{args.split}: {len(records)} событий; эталон готов")


if __name__ == "__main__":
    main()
