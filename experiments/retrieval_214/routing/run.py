"""Подготовка снимка и парное чтение Python API. См. PLAN.md."""

import argparse
from collections import Counter
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import sqlite3
import sys
from time import perf_counter_ns
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
MAX_CALLS = 12
MAX_BYTES = 24576


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="Снимок исходников или распакованный wheel")
    parser.add_argument("--corpus", type=Path, required=True)
    modes = parser.add_subparsers(dest="action", required=True)
    build = modes.add_parser("build")
    build.add_argument("--extended", action="store_true")
    run = modes.add_parser("measure")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--tag", required=True)
    run.add_argument("--smoke", action="store_true")
    run.add_argument("--reverse", action="store_true")
    return parser.parse_args()


def direct(method, request, question, workspace, page):
    """Аргументы прямого чтения определяются только входом, без ожидаемых ID."""
    target = {key: request[key] for key in ("version", "conditions") if key in request}
    query = request.get("query") or request.get("task_id") or request.get("key") or question
    fields = dict(workspace=workspace, **target)
    if method == "describe_project":
        return {}
    if method == "next_step":
        return dict(fields, query=query, cursor=page)
    if method in ("recall", "context"):
        common = dict(query=query, page=page or "first", strict=True, require_match=True, **target)
        if method == "recall":
            return dict(common, include_archive=request.get("mode") == "archive_search", require_origin=True)
        apply = "conditions" in target and "version" in target
        return dict(common, workspace=workspace, for_use=apply, require_origin=apply, semantic=True)
    if method == "select":
        return dict(fields, task_id=request["task_id"], ids=request["claim_ids"], joint=True)
    if method == "brief":
        return dict(fields, task_id=request["task_id"], strict=True, require_origin=True)
    if method == "rule_trace":
        return dict(fields, key=request["key"], strict=True)
    if method == "task_diff":
        return dict(fields, task_id=request["task_id"], from_revision=request["from_revision"],
                    to_revision=request["to_revision"])
    if method == "recheck_plan":
        return dict(fields, max_checks=request["max_checks"], strict=True)
    raise ValueError(f"Unknown direct route {method}")


def parameters(method, case, workspace, page):
    request = case["request"]
    if method == "retrieve":
        options = dict(request, workspace=workspace)
        if page or "query" in request and request.get("mode") != "archive_search":
            options["page"] = page or "first"
        return options
    return direct(method, request, case["question"], workspace, page)


def response_page(method, response):
    if method == "recall":
        return response["current"].get("next_page")
    return response.get("next_page")


def measure(reader, method, case, fixtures, actions):
    """Записываем каждый обмен. Проверки разметки вынесены в отдельный процесс."""
    canonical = fixtures.canonical
    fail = case["encoder"] == "unavailable"
    restarted = False
    calls = []
    seen = set()
    page = None
    while len(calls) < MAX_CALLS:
        params = parameters(method, case, reader.scope, page)
        if case["encoder"] == "off":
            model = nullcontext()
        elif fail:
            error = fixtures.embeddings.EncoderError("local fixture encoder unavailable")
            model = patch.object(fixtures.embeddings, "load", side_effect=error)
        else:
            model = patch.object(fixtures.embeddings, "load", return_value=fixtures.FixtureEncoder())
        envelope = dict(method=method, arguments=params)
        record = dict(envelope, request_bytes=len(canonical(envelope).encode()), fault=fail)
        # Продолжение lex: использует поверхностную копию ProjectStore.
        # Обе копии должны пополнять один счётчик обращений.
        reader.sql.clear()
        actions.clear()
        with model:
            start = perf_counter_ns()
            try:
                reply = getattr(reader, method)(**params)
                record["response"] = reply
            except Exception as exc:
                reply = dict(error=type(exc).__name__, message=str(exc))
                record["exception"] = reply
            size = len(canonical(reply).encode())
            elapsed = (perf_counter_ns() - start) / 1e6
        record.update(bytes=size, elapsed_ms=elapsed, sqlite=reader.sql["statements"], actions=actions.copy())
        calls.append(record)
        if elapsed > 60000 or size > MAX_BYTES:
            return calls, "timeout" if elapsed > 60000 else "byte_limit"
        message = reply.get("message", "").lower()
        restart = reply.get("status") in ("restart", "restart_required") or (
            "exception" in record and ("restart" in message or "first page" in message))
        if restart and page and fail and not restarted:
            restarted = True
            record["restart"] = True
            page = None
            seen.clear()
            continue
        if "exception" in record:
            return calls, "exception"
        page = response_page(method, reply)
        if not page:
            return calls, "complete"
        if page in seen:
            return calls, "cycle"
        seen.add(page)
        fail = case["encoder"] == "fails_after_first" or fail
    return calls, "call_limit"


def run_series(args, fixtures, repo):
    actions = []

    def observe(event, args):
        if event in ("subprocess.Popen", "os.system", "os.exec", "os.spawn", "socket.connect"):
            actions.append(event)

    sys.addaudithook(observe)

    class Reader(fixtures.ProjectStore):
        def __init__(self, *args, **kwargs):
            self.sql = Counter()
            super().__init__(*args, **kwargs)

        def _connect(self, **kwargs):
            db = super()._connect(**kwargs)
            db.set_trace_callback(self.statement)
            return db

        def statement(self, sql):
            self.sql["statements"] += 1

    def load_rows(name):
        return [json.loads(line) for line in (root / name).read_text("utf-8").splitlines()]

    root = args.corpus.resolve(strict=True)
    manifest, = load_rows("manifest.json")
    for name in ("inputs.jsonl", "labels.jsonl", "fixtures.py", "PLAN.md"):
        path = (root if name.endswith(".jsonl") else HERE) / name
        if fixtures.file_hash(path) != manifest["files"][name]:
            raise ValueError("Generator, protocol or fixture changed: " + name)
    cases = load_rows("inputs.jsonl")
    labels = {row["case_id"]: row for row in load_rows("labels.jsonl")}
    assert len(labels) == len(cases) == len({row["case_id"] for row in cases})
    out = args.out.resolve()
    out.mkdir(parents=True)
    source_files = {p.name: fixtures.file_hash(p) for p in sorted((repo / "continuum_next").glob("*.py"))}
    version = fixtures.continuum_next.__version__
    code = sha256(fixtures.canonical(source_files).encode()).hexdigest()
    repeats = 2 if args.smoke else 6
    auto = hasattr(Reader, "retrieve")
    info = dict(variant=args.tag, version=version, code=code, modules=source_files,
                manifest=fixtures.file_hash(root / "manifest.json"), python=platform.python_version(),
                sqlite=sqlite3.sqlite_version, platform=platform.system(), repeats=repeats, automatic=auto,
                reverse=args.reverse, byte_limit=MAX_BYTES, call_limit=MAX_CALLS, timeout_ms=60000,
                experiment={p.name: fixtures.file_hash(p) for p in HERE.glob("*.py")})
    fixtures.save_lines(out / "run.json", [info])
    n = 0
    with (out / "raw.jsonl").open("x", encoding="utf-8", newline="\n") as raw:
        for i, case in enumerate(cases):
            group = case["group"]
            project = manifest["projects"][group]
            label = labels[case["case_id"]]
            strategies = dict(always="recall", manual=label["manual"], best=label["best"])
            if auto:
                strategies["auto"] = "retrieve"
            readers = {}
            for name in strategies:
                folder = root / group
                home = out / "copies" / case["case_id"] / name
                shutil.copytree(folder / "profile", home)
                binding = fixtures.resolve_project(folder / "reader", home)
                if project["project"] != binding.describe() or fixtures.file_hash(binding.db) != project["database"]:
                    raise ValueError("Different project or journal: " + group)
                model = folder / "encoder" if case["encoder"] != "off" else None
                start = perf_counter_ns()
                reader = Reader(binding, actor="reader", strict=True, encoder_dir=model)
                startup = (perf_counter_ns() - start) / 1e6
                readers[name] = reader, startup, reader.audit(reader.scope)
            rows = []
            for repeat in range(repeats + 1):
                order = list(strategies)
                if (i + repeat + int(args.reverse)) % 2:
                    order.reverse()
                for position, name in enumerate(order):
                    reader, startup, _ = readers[name]
                    calls, status = measure(reader, strategies[name], case, fixtures, actions)
                    rows.append(dict(case=case, variant=args.tag, version=version, code=code,
                                     strategy=name, snapshot=project["snapshot"], index_bytes=project["index_bytes"],
                                     phase="warm" if repeat else "cold", repeat=repeat, position=position,
                                     startup_ms=startup if not repeat else None, calls=calls, status=status))
            for name, (reader, _, before) in readers.items():
                after = reader.audit(reader.scope)
                journal = fixtures.journal(reader.path, measure_index=False)
                unchanged = before == after and journal["snapshot"] == project["snapshot"]
                for row in rows:
                    if row["strategy"] == name:
                        row.update(unchanged=unchanged, final_snapshot=journal["snapshot"])
            for row in rows:
                print(fixtures.canonical(row), file=raw)
            raw.flush()
            n += len(rows)
    print(f"{args.tag}: {len(cases)} cases, {n} measurements, retrieve={auto}")


def main():
    args = arguments()
    repo = args.repo.resolve(strict=True)
    sys.path[:0] = [str(HERE), str(repo)]
    import fixtures

    if Path(fixtures.continuum_next.__file__).resolve().parent != repo / "continuum_next":
        raise ImportError("Unexpected continuum_next")
    if args.action == "build":
        fixtures.build(args.corpus.resolve(), args.extended)
    else:
        run_series(args, fixtures, repo)


if __name__ == "__main__":
    main()
