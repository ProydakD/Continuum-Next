"""Сохранить полные запросы и ответы stdio, меняя порядок вариантов в каждой паре."""

from argparse import ArgumentParser
from contextlib import ExitStack, closing
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import platform
import shutil
import sqlite3
import sys
from time import perf_counter

from fixtures import fingerprint, raw, save
from reader import combinations, read
from stdio import MAX_CALLS, Rejected, TIMEOUT, session


def load(path):
    return json.loads(path.read_bytes())


def inspect(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        events = db.execute("SELECT * FROM events ORDER BY seq")
        digest = sha256()
        for row in events:
            digest.update(raw(row))
        result = dict(events_sha256=digest.hexdigest(), db_bytes=path.stat().st_size)
        try:
            result["index_bytes"] = db.execute(
                "SELECT SUM(pgsize) FROM dbstat WHERE name GLOB 'search_*' OR name GLOB 'sqlite_autoindex_search_*'"
            ).fetchone()[0]
        except sqlite3.OperationalError as exc:
            if "no such table: dbstat" not in str(exc):
                raise
            with closing(sqlite3.connect(":memory:")) as copy:
                db.backup(copy)
                page_size = copy.execute("PRAGMA page_size").fetchone()[0]
                free = copy.execute("PRAGMA freelist_count").fetchone()[0]
                for table in ("search_terms", "search_snapshots", "search_dirty", "search_vectors"):
                    copy.execute(f"DROP TABLE IF EXISTS {table}")
                released = copy.execute("PRAGMA freelist_count").fetchone()[0] - free
                result.update(index_bytes=released * page_size, index_method="freelist_delta")
        return result


def restore(original, target):
    with closing(sqlite3.connect(original.as_uri() + "?mode=ro", uri=True)) as source, \
            closing(sqlite3.connect(target)) as destination:
        source.backup(destination)


def trial(client, query, mode, budget, state):
    client.calls = []
    try:
        actual = read(client, query, mode, budget, state)
    except Rejected as exc:
        actual = dict(rejected=str(exc))
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        actual = dict(reader_error=f"{type(exc).__name__}: {exc}")
    return dict(**query, mode=mode, budget=budget, actual=actual, traffic=client.calls)


def collect(options, repos):
    root, out = options.fixtures.resolve(strict=True), options.out.resolve()
    manifest = load(root / "manifest.json")
    for filename, digest in manifest["hashes"].items():
        if sha256((root / filename).read_bytes()).hexdigest() != digest:
            raise ValueError(f"fixture changed: {filename}")
    queries = load(root / "inputs.json")
    out.mkdir(parents=True)
    metadata = dict(fixtures=str(root), fixture=manifest, repeats=options.repeats, python=sys.version,
                    platform=platform.platform(), sqlite=sqlite3.sqlite_version, mcp=version("mcp"),
                    timeout=TIMEOUT, max_calls=MAX_CALLS, command=sys.argv, variants={})
    if metadata["mcp"] != "2.3.0":
        raise RuntimeError("Expected mcp==2.3.0")
    original = {phase: inspect(root / phase / manifest["db"]) for phase in ("before", "after")}
    metadata["original"] = original
    with ExitStack() as stack:
        clients = {}
        for variant, repo in repos.items():
            logs = out / variant
            logs.mkdir()
            profile = logs / "profile"
            shutil.copytree(root / "before", profile)
            db = profile / manifest["db"]
            start = perf_counter()
            client = stack.enter_context(session(repo, root / "reader", profile, logs))
            intro = client.start()
            ready = round((perf_counter() - start) * 1000, 3)
            save(logs / "startup.json", client.calls)
            metadata["variants"][variant] = dict(repo=str(repo), source_sha256=fingerprint(repo),
                                                  version=intro["serverInfo"]["version"], startup_ms=ready)
            stream = stack.enter_context((logs / "raw.jsonl").open("xb"))
            clients[variant] = (client, stream, db)
        save(out / "run.json", metadata)
        audits = stack.enter_context((out / "audits.jsonl").open("xb"))
        for repeat in range(options.repeats + 1):
            order = list(clients)
            if repeat and repeat % 2 == 0:
                order.reverse()
            for variant in order:
                client, stream, db = clients[variant]
                state = {}
                print(f"{variant} {repeat}/{options.repeats}", flush=True)
                for phase in ("before", "after"):
                    if repeat or phase == "after":
                        restore(root / phase / manifest["db"], db)
                    initial = inspect(db)
                    if initial["events_sha256"] != original[phase]["events_sha256"]:
                        raise ValueError("unexpected input journal")
                    for query in queries:
                        if query["phase"] != phase:
                            continue
                        for mode, budget in combinations(query, client.schemas):
                            row = trial(client, query, mode, budget, state)
                            row.update(variant=variant, repeat=repeat, split=manifest["split"],
                                       seed=manifest["seed"], snapshot=manifest["snapshots"][phase]["anchor"])
                            stream.write(raw(row) + b"\n")
                            stream.flush()
                    final = inspect(db)
                    audits.write(raw(dict(variant=variant, repeat=repeat, phase=phase, initial=initial, final=final))
                                 + b"\n")
                    if initial["events_sha256"] != final["events_sha256"]:
                        raise ValueError("journal mutated while reading")
    for variant, repo in repos.items():
        if metadata["variants"][variant]["source_sha256"] != fingerprint(repo):
            raise ValueError(f"implementation changed during run: {variant}")
    save(out / "complete.json", dict(variants=list(repos), repeats=options.repeats, exit_code=0))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--variant", action="append", required=True, metavar="NAME=DIR")
    parser.add_argument("--repeats", type=int, default=4, help="0 for smoke, 4 for paired measurements")
    options = parser.parse_args()
    repos = {}
    for value in options.variant:
        name, _, folder = value.partition("=")
        if not name or Path(name).name != name or name in repos or name == ".." or not folder:
            parser.error("Use a unique variant NAME=DIR")
        repo = Path(folder).resolve(strict=True)
        if not (repo / "continuum_next" / "__init__.py").is_file():
            parser.error("Provide unpacked modules")
        repos[name] = repo
    if options.repeats < 0:
        parser.error("negative repeats")
    # Общий старый декодер таблиц context (первая, опорная версия).
    sys.path.insert(0, str(next(iter(repos.values()))))
    collect(options, repos)


if __name__ == "__main__":
    main()
