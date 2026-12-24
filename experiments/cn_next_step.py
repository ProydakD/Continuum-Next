"""Открытая диагностика E4 (уровень 1): независимые профили, без чата, модели-агента и API."""
from __future__ import annotations

import argparse
from collections import defaultdict
from importlib.metadata import version
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter

from .cn_comparison.sandbox import MODEL, digest, environment, install_encoder, ms, packed, snapshot

REPO = Path(__file__).resolve().parents[1]
READER = Path(__file__).with_name("cn_next_step_reader.py")
RESERVE = "trading/lots/readReserve.ts"
WINDOWS = r"C:\Stock Tools\billing\readTotal.ts"
LOGIN = "sign_in/AuditEngine.ts"
NETWORK = "src/api/retry.ts"
TARGET = dict(version="v2", conditions="dev")
TRANSFER = dict(TARGET, query="billing/tax.ts")
SEED = 20261224


def document(source, title, *, workspace="lab", revision="v2", count=1):
    task = dict(workspace=workspace, title=title, objective="Check", next_step="inspect proposal", version=revision)
    entries = []
    for i in range(count):
        key = f"component{i}"
        entries.extend([dict(kind="claim", id=key, text=f"{title}: verified component {i}."),
                        dict(kind="evidence", id=f"sample{i}", claim=key, text="Observed output of the fixture",
                             source=source, conditions="dev", stance="supports", sha256=digest(b"original"))])
    if count > 1:
        entries.append(dict(kind="attempt", id="prior", hypotheses=["component0"], status="failed",
                            text="Run preliminary preview", source="report", seconds=3, cost=0, **TARGET,
                            retry_when="Environment changes", result="Read aborted"))
    return dict(task=task, entries=entries)


def corpus():
    docs = []
    for workspace in ("six", "lab"):
        docs.append(document(RESERVE, "Reserve quote", workspace=workspace, revision="v1"))
        for name in ("order", "fulfilment", "supplier", "discount", "weight"):
            docs.append(document(f"inventory/{name}.ts", name, workspace=workspace))
    docs.extend([document("lots/trading/readReserve.ts", "Other market"),
                 document("trading/lot/readReserve.ts", "Old reader"),
                 document("trading/lots/readReverse.ts", "Reverse ledger"),
                 document(WINDOWS, "Billing"), document(LOGIN, "Сбой авторизации AuditEngine.readSummary"),
                 document(NETWORK, "Network connection error"),
                 document(RESERVE, "Other project", workspace="foreign")])
    cases = []

    def add(family, query, source=None, *, workspace="lab", case_sensitive=True):
        item = dict(TARGET, workspace=workspace, query=query, case_sensitive=case_sensitive)
        expected = None
        if source:
            doc, = [d for d in docs if d["task"]["workspace"] == workspace and d["entries"][1]["source"] == source]
            use = doc["task"]["version"] == TARGET["version"]
            expected = dict(source=source, action="use" if use else "recheck",
                            text=doc["entries"][0]["text"] if use else None)
        cases.append(dict(family=family, input=item, expected=expected))

    add("exact-six", RESERVE, RESERVE, workspace="six")
    add("absent-six", "anatomy/teeth/classifyMolar.ts", workspace="six")
    add("permutation", RESERVE, RESERVE)
    add("same-basename", "trading/lot/readReserve.ts", "trading/lot/readReserve.ts")
    add("same-basename-negative", "lots/lot/readReserve.ts")
    add("separators", RESERVE.replace("/", "\\"), RESERVE)
    add("wrong-case", RESERVE.upper())
    add("windows", WINDOWS, WINDOWS)
    add("windows-fold", WINDOWS.lower(), WINDOWS, case_sensitive=False)
    add("folder", "tools/billing/readTotal.ts")
    add("foreign", RESERVE, RESERVE, workspace="foreign")
    add("foreign-negative", LOGIN, workspace="foreign")
    add("symbol", "AuditEngine.readSummary", LOGIN)
    add("symbol-form", "read_summary", LOGIN)
    add("wrong-symbol", "AuditEngine.writeSummary")
    add("ru", "ошибка входа", LOGIN)
    add("en", "login failure", LOGIN)
    add("paraphrase", "сбой сетевого подключения", NETWORK)
    add("typo", "autentication failure", LOGIN)
    add("path-typo", "trading/lots/readReseve.ts")
    add("unrelated", "ornithology migration")
    add("suffix", ".ts")
    return docs, cases


def materials():
    docs, cases = corpus()
    transfer = document(TRANSFER["query"], "Tax schedule", count=8)
    note = dict(TARGET, source=TRANSFER["query"], sha256=digest(b"original"),
                claims={x["id"]: x["text"] for x in transfer["entries"] if x["kind"] == "claim"},
                failures={"prior": "avoid_repeat"}, proposal="inspect_proposal", on_change="review")
    return dict(documents=docs, search=cases, transfer=transfer, note=note, target=TRANSFER)


def assignments(encoder, mcp):
    jobs = []
    for release in ("B6", "START", "B7"):
        modes = ["plain", "source", "topics"]
        if release != "B6":
            modes.append("strict")
        if release == "B7":
            modes.append("step")
        if encoder:
            modes.append("encoder")
            if release == "B7":
                modes.append("step_encoder")
        jobs.extend(dict(stage="search", release=release, mode=mode) for mode in modes)
    for cap in (2048, 4096, 8192):
        for state in ("current", "changed"):
            for interface in (["python", "cli", "mcp"] if mcp else ["python", "cli"]):
                for mode in ("context", "brief", "compact_context", "fit_compact", "next_step", "note"):
                    if mode != "note" or interface == "python":
                        jobs.append(dict(stage="transport", release="B7" if mode != "note" else "B2",
                                         interface=interface, mode=mode, state=state, cap=cap))
    Random(SEED).shuffle(jobs)
    return jobs


def invoke(root, python, **request):
    env = environment(root)
    env["PYTHONPATH"] = str(root / "lib")
    proc = subprocess.run([python, "-B", "-P", "-X", "utf8", "reader.py"], input=packed(request),
                          cwd=root, env=env, capture_output=True, timeout=60)
    if proc.returncode:
        error = proc.stderr.decode("utf-8", "replace").replace(str(root), "<profile>")
        raise RuntimeError(f"reader exit {proc.returncode}: {error[-600:]}")
    return json.loads(proc.stdout)


def run_one(job, root, source, inputs, args):
    shutil.copyfile(READER, root / "reader.py")
    note = job["mode"] == "note"
    search = job["stage"] == "search"
    encode = job["mode"].endswith("encoder")
    engine, python = None, sys.executable
    if not note:
        shutil.copytree(source, root / "lib")
    start = perf_counter()
    if encode:
        install_encoder(root, args.model_cache)
        engine = str(root / ".cache/chroma/onnx_models/all-MiniLM-L6-v2/onnx")
        python = args.encoder_python
    if note:
        (root / "note.json").write_bytes(packed(inputs["note"]))
    else:
        docs = inputs["documents"] if search else [inputs["transfer"]]
        prepared = invoke(root, python, stage="write", documents=docs, encoder=engine)
    if not search:
        if not note:
            spec = dict(kind="file", path="fixture", source=TRANSFER["query"], conditions="dev")
            (root / "watch.json").write_bytes(packed(dict(workspace="lab", sources=[spec])))
        (root / "fixture").write_bytes(b"original" if job["state"] == "current" else b"changed")
    cost = dict(preparation_ms=ms(start), storage_bytes=sum(p.stat().st_size for p in root.iterdir()
                                                          if p.is_file() and p.name != "reader.py"))
    started = perf_counter()
    if search:
        rows = invoke(root, python, stage="search", mode=job["mode"], encoder=engine,
                      inputs=[case["input"] for case in inputs["search"]])
        result = dict(rows=rows, **prepared)
    else:
        result = invoke(root, python, stage="note" if note else "transport", mode=job["mode"],
                        target=TRANSFER, interface=job["interface"], cap=job["cap"])
    return dict(cost, reading_ms=ms(started), observed=result)


def rank(rows, cases):
    summary = []
    for row in rows:
        obs = row.get("observed", {})
        values = obs.get("rows", [None] * len(cases)) if row["status"] != "ok" else obs["rows"]
        if len(values) != len(cases):
            raise ValueError("incomplete search series")
        results = []
        for case, value in zip(cases, values, strict=True):
            expected = case["expected"]
            top = value["indexed"] if value else {}
            sources = [obs["sources"][key] for key in top.get("ids", [])]
            found = expected and expected["source"] in sources
            position = sources.index(expected["source"]) + 1 if found else None
            first = position == 1
            action = first and top["action"] == expected["action"]
            answer = action and top["text"] == expected["text"]
            results.append(dict(rank=position, first=first, found=bool(found), action=action, answer=answer,
                                false_hit=not expected and bool(sources), parity=bool(value and top == value["scan"]),
                                warning=action and top["action"] != "use" and bool(top["reasons"])))
        summary.append(dict(release=row["job"]["release"], mode=row["job"]["mode"], status=row["status"],
                            **{k: sum(bool(r[k]) for r in results) for k in results[0] if k != "rank"},
                            ranks=[r["rank"] for r in results]))
    return summary


def transport(rows, note):
    results = defaultdict(list)
    for row in rows:
        job = row["job"]
        assignments = results[job["interface"], job["mode"], job["cap"]]
        if row["status"] != "ok":
            assignments.append(dict(complete=False))
            continue
        obs = row["observed"]
        stable = job["state"] == "current"
        expected = {key: ["use", text] if stable else ["recheck", None] for key, text in note["claims"].items()}
        done = (obs["records"] == expected and obs["sources"] == [note["source"]]
                and obs["failures"] == note["failures"]
                and obs["operation"] == (note["proposal"] if stable else note["on_change"]))
        wire = obs["traffic"]
        consumed = sum(t["request"] + t["response"] for t in wire)
        assignments.append(dict(complete=done, first_records=obs["first"]["records"],
                                first_warnings=obs["first"]["warnings"], first_failed=obs["first"]["failed"],
                                first_bytes=obs["first"]["response_bytes"],
                                complete_in_wire_cap=done and consumed <= job["cap"],
                                calls=sum(t["method"] not in ("initialize", "notifications/initialized") for t in wire),
                                over_cap=sum(t.get("json", 0) > job["cap"] for t in wire),
                                request_bytes=sum(t["request"] for t in wire),
                                response_bytes=sum(t["response"] for t in wire),
                                json_bytes=sum(t.get("json", 0) for t in wire)))
    return [dict(interface=key[0], mode=key[1], cap=key[2], n=len(values),
                 **{k: sum(item.get(k, 0) for item in values) for k in set().union(*values)})
            for key, values in sorted(results.items())]


def recount(root):
    raw = (root / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    rows = [json.loads(line) for line in (root / "trials.jsonl").read_bytes().splitlines()]
    if [r["job"] for r in rows] != manifest["jobs"] or any(r["manifest"] != digest(raw) for r in rows):
        raise ValueError("incomplete, duplicate, reordered or mismatched assignments")
    data = manifest["inputs"]
    cases = data["search"]
    return dict(schema="cn.e4.metrics/1", assigned=len(rows), errors=sum(r["status"] != "ok" for r in rows),
                positive=sum(bool(c["expected"]) for c in cases), negative=sum(not c["expected"] for c in cases),
                warnings=sum((c["expected"] or {}).get("action") == "recheck" for c in cases),
                search=rank([r for r in rows if r["job"]["stage"] == "search"], cases),
                transport=transport([r for r in rows if r["job"]["stage"] == "transport"], data["note"]),
                total_ms=round(sum(row["wall_ms"] for row in rows), 3), api_usd=0, tokens=None, agent_action=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recount", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--start", type=Path)
    parser.add_argument("--candidate", type=Path, default=REPO)
    parser.add_argument("--model-cache", type=Path)
    parser.add_argument("--encoder-python", type=Path)
    parser.add_argument("--no-mcp", action="store_true")
    args = parser.parse_args()
    if args.recount:
        print(packed(recount(args.recount)).decode())
        return
    if not (args.out and args.start and args.base) or bool(args.model_cache) != bool(args.encoder_python):
        parser.error("supply --out, --base, --start and optionally --model-cache with --encoder-python")
    jobs = assignments(bool(args.model_cache), not args.no_mcp)
    inputs = materials()
    if args.encoder_python:
        args.encoder_python = args.encoder_python.resolve(strict=True)
        if digest(args.model_cache.read_bytes()) != MODEL:
            parser.error("unexpected MiniLM archive")
    with tempfile.TemporaryDirectory() as work:
        frozen = {}
        for name, repo in {"B6": args.base, "START": args.start, "B7": args.candidate}.items():
            path = frozen[name] = Path(work) / name
            for py in (repo / "continuum_next").rglob("*.py"):
                dst = path / py.relative_to(repo)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(py, dst)
            if snapshot(path) != snapshot(repo):
                raise ValueError("source changed while copying")
        manifest = packed(dict(schema="cn.e4/1", seed=SEED, jobs=jobs, inputs=inputs, level=1,
                               plan=digest((REPO / "artifacts/cn-next-01/plan.json").read_bytes()),
                               python=sys.version, mcp=None if args.no_mcp else version("mcp"),
                               model_archive=MODEL if args.model_cache else None, reader=digest(READER.read_bytes()),
                               driver=digest(Path(__file__).read_bytes()), snapshots={k: snapshot(v) for k, v in frozen.items()},
                               limits=dict(model_calls=0, usd=0, seconds_per_process=60, workers=1))) + b"\n"
        args.out.mkdir(parents=True)
        (args.out / "manifest.json").write_bytes(manifest)
        with (args.out / "trials.jsonl").open("xb") as file:
            for job in jobs:
                row = dict(job=job, manifest=digest(manifest))
                started = perf_counter()
                try:
                    with tempfile.TemporaryDirectory() as profile:
                        result = run_one(job, Path(profile), frozen.get(job["release"]), inputs, args)
                        row.update(status="ok", **result)
                except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
                    status = "timeout" if isinstance(error, subprocess.TimeoutExpired) else "error"
                    row.update(status=status, reason=str(error))
                file.write(packed(dict(row, wall_ms=ms(started))) + b"\n")
                file.flush()
    metrics = recount(args.out)
    (args.out / "metrics.json").write_bytes(packed(metrics) + b"\n")
    print({k: metrics[k] for k in ("assigned", "errors", "total_ms")})
    if metrics["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
