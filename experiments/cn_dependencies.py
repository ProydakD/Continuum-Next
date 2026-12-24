"""Открытый локальный пилот E2: JS + Git + выполненные Node-тесты + новый сеанс Store."""
from __future__ import annotations

import argparse
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter

from continuum_next import Store
from continuum_next.dependencies import digest
from continuum_next.dependency_ci import NodeReport, node_receipt, review_reports
from continuum_next.ledger import canonical, unique_fields
from .cn_dependencies_metrics import compare, score

ROOT = Path(__file__).resolve().parents[1]
TARGET = dict(module="reader.mjs", export="read", argument=0, input="GET /items 200 application/json")
# История до и после. Каждому проекту — свои checkout, процесс чтения и БД.
DIRECT = "export function read(row){ return row.count; }\n"
CASES = {
    "dev-move": ({"old.mjs": DIRECT}, {"reader.mjs": DIRECT}, "{count:3}", "counter", "counter"),
    "dev-rename": ({"reader.mjs": "export function previous(row){return row.cost;}\n"},
                   {"reader.mjs": "// return row.tax;\nexport function read({fee:f}){return f;}\n"},
                   "{fee:2}", "price-v1", "price-v2"),
    "dev-reexport": ({"reader.mjs": "export {select as read} from './impl.mjs';\n",
                      "impl.mjs": "export const select = x => x.meta['units'];\n"},
                     {"reader.mjs": "export {select as read} from './impl.mjs';\n",
                      "impl.mjs": "export const select = x => x.meta['units'];\n"},
                     "{meta:{units:3}}", "units", "units"),
    "dev-dynamic": ({"reader.mjs": "export function read(x){return x[Object.keys(x)[0]];}\n"},
                    {"reader.mjs": "export function read(x){return x[Object.keys(x)[0]];}\n"},
                    "{weight:3}", "runtime", "runtime"),
    "dev-branch": ({"reader.mjs": "export function read(row){return row.size;}\n"},
                   {"reader.mjs": "export function read(row){if(row) return row.size; return row.size;}\n"},
                   "{size:3}", "sizing", "sizing"),
}
# Разметка оценщика, не аргументы извлечения.
TRUTH = {
    "dev-move": (["count"], ("old.mjs", "read"), "support", "reader.mjs", 1),
    "dev-rename": (["fee"], ("reader.mjs", "previous"), "contradicts", "reader.mjs", 2),
    "dev-reexport": (["meta", "units"], None, "support", "impl.mjs", 1),
    "dev-dynamic": (None, None, "support", "reader.mjs", 1),
    "dev-branch": (["size"], None, "support", "reader.mjs", 1),
}
VARIANTS = ("weak", "ast", "ast+git", "ast+ci", "full", "reviewed")


def _write(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(canonical(value) + "\n")


def _load(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)


def _environment():
    env = {k: v for k, v in os.environ.items()
           if k.upper() in ("SYSTEMROOT", "PATH", "PATHEXT", "TEMP", "TMP", "PYTHONPATH", "WINDIR")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_AUTHOR_DATE="2025-01-01T00:00:00Z", GIT_COMMITTER_DATE="2025-01-01T00:00:00Z")
    return env


def _git(root, *args):
    return subprocess.run(["git", "-c", "user.name=experiment", "-c", "user.email=dev@example.invalid",
                           "-C", str(root), *args], env=_environment(), stdin=subprocess.DEVNULL,
                          capture_output=True, check=True, timeout=15).stdout.decode().strip()


def _commit(root, code: dict, job, sample):
    for name in root.glob("*.mjs"):
        if name.name not in code:
            name.unlink()
    suite = ("import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
             "import { read as value } from './reader.mjs';\n"
             f"test('{job}',()=>assert.equal(value({sample}),3));\n")
    for path, body in {**code, "check.mjs": suite}.items():
        (root / path).write_bytes(body.encode())
    _git(root, "add", ".")
    _git(root, "commit", "-q", "--allow-empty", "-m", "synthetic input")
    return _git(root, "rev-parse", "HEAD")


def _test(root, path, job, scope):
    process = subprocess.run(["node", "--test", "--test-reporter=junit", "check.mjs"], env=_environment(),
                             cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    (root / path).write_bytes(process.stdout)
    return NodeReport(root / path, root / "sources.json", process.returncode, job, scope["version"], scope["conditions"])


def _edge(src, dst, relation, scope, path, line):
    return {"from": src, "to": dst, "relation": relation, "scope": scope, "site": {"path": path, "line": line}}


def _truth(project, scope, git_scope, ref):
    field, old, outcome, name, line = TRUTH[project]
    reader = {k: TARGET[k] for k in ("module", "export", "argument")}
    job = {"check": CASES[project][-1]}
    case = {"path": "check.mjs", "test": job["check"]}
    source = {"source": "ci:" + job["check"],
              "sha256": digest(["continuum.suite-artifact/1", ref["suite_sha256"], ref["artifact_sha256"]])}
    truth = [_edge(reader, case, "related", scope, "check.mjs", 4),
             _edge(job, case, "related", scope, "check.mjs", 4),
             _edge(job, source, outcome, scope, "report.xml", 2),
             _edge(job, {"claim": "prior"}, "related", scope, "check.mjs", 4)]
    if field:
        truth.append(_edge(reader, {"property": field, "operation": TARGET["input"]}, "requires", scope, name, line))
    if old:
        truth.append(_edge({"path": old[0], "symbol": old[1]}, {"path": "reader.mjs", "symbol": "read"},
                           "related", git_scope, "reader.mjs", line))
    return truth


def _review(path, report, reference, previous, scope):
    store = Store(path, actor="author")
    task = store.create_task("Check reader", "CI", "inspect", version=scope["version"])["id"]
    store.claim_task(task, expected_revision=1)
    store.checkpoint_task(task, "inspect", "previous claim", expected_revision=2, release=False, entries=[
        dict(kind="claim", id="prior", text="Reader job succeeds", test=previous, scope=scope["conditions"])])
    reports = [(report, reference)]
    known = {claim["id"] for claim in store.handoff(task)["claims"]}
    first = review_reports(store, task, reports)
    if store.audit()["events"] != 3:
        raise ValueError("preview wrote an event")
    initial = first["candidates"][0]["claims"]
    automatic = [key for key in initial if key in known]
    # Верхняя оценка после явного решения владельца. Не выдавать за человеческое время.
    correction = initial != ["prior"]
    started = perf_counter()
    if correction:
        bindings = [dict(claim="prior", check=report.job, source="ci:" + report.job,
                         project_version=report.commit, conditions=report.conditions)]
        reviewed = review_reports(store, task, reports, bindings=bindings)
    else:
        bindings, reviewed = None, first
    correction_ms = (perf_counter() - started) * 1000 if correction else 0
    applied = review_reports(store, task, reports, bindings=bindings, accept=reviewed["digest"],
                             groups=[0], result="confirmed job binding", next_step="inspect")
    packet = Store(path, actor="reader").handoff(task)
    persisted = packet["evidence"][0]
    state = next(c["state"] for c in packet["claims"] if c["id"] == "prior")
    return {"initial": initial, "automatic": automatic, "binding": bindings, "published": applied["published"],
            "claim": persisted["claim"], "stance": persisted["stance"], "state": state,
            "corrections": int(correction), "scripted_ms": correction_ms, "human_minutes": None}


def _trial(root, project):
    prepare = perf_counter()
    old, new, sample, previous, job = CASES[project]
    _git(root, "init", "-q")
    base = _commit(root, old, previous, sample)
    head = _commit(root, new, job, sample)
    paths = sorted(old.keys() | new.keys())
    files = {path: sha256((root / path).read_bytes()).hexdigest() for path in new}
    _write(root / "sources.json", files)
    scope = dict(version=head, conditions="node-local")
    git_scope = dict(scope, base=base, checkout=digest(str(root.resolve())), working_tree=digest(files))
    reference = node_receipt(_test(root, "registration.xml", job, scope))
    # Входы читателя не содержат исходного результата CI, только согласованную идентичность.
    reference = {k: reference[k] for k in ("kind", "job", "environment", "commit", "artifact_kind",
                                          "artifact_sha256", "suite_sha256")}
    report = _test(root, "report.xml", job, scope)
    request = dict(base=base, paths=paths, target=TARGET, scope=scope, reference=reference,
                   exit_code=report.exit_code, job=job)
    started = perf_counter()
    worker = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "experiments.cn_dependencies_reader", str(root)],
                            input=canonical(request).encode(), cwd=ROOT, capture_output=True, timeout=60, env=_environment())
    if worker.returncode:
        raise RuntimeError(worker.stderr.decode(errors="replace")[-1200:])
    auto = json.loads(worker.stdout)
    latency = (perf_counter() - started) * 1000
    before_review = perf_counter()
    review = _review(root / "task.db", report, reference, previous, scope)
    return {"project": project, "request": request, "git_scope": git_scope, "auto": auto, "review": review,
            "reader_ms": latency, "preparation_ms": (started - prepare) * 1000,
            "review_and_application_ms": (perf_counter() - before_review) * 1000,
            "db_bytes": (root / "task.db").stat().st_size}


def _rows(trial):
    project, auto, review = trial["project"], trial["auto"], trial["review"]
    request = trial["request"]
    scope = request["scope"]
    truth = _truth(project, scope, trial["git_scope"], request["reference"])
    binding = _edge({"check": request["job"]}, {"claim": review["claim"]}, "related", scope, "check.mjs", 4)
    ast = auto["projection"]["edges"] + auto["tests"]["edges"]
    git, ci = auto["history"]["edges"], auto["ci"]["edges"]
    before = [_edge({"check": request["job"]}, {"claim": key}, "related", scope, "check.mjs", 4)
              for key in review["automatic"]]
    variants = [auto["weak"], ast, ast + git, ast + ci + before, ast + git + ci + before, ast + git + ci + [binding]]
    rows = []
    for mode, edges in zip(VARIANTS, variants, strict=True):
        issues = (([] if auto["weak"] else ["no_literal"]) if mode == "weak"
                  else auto["projection"]["issues"] + auto["tests"]["issues"])
        if mode in ("ast+git", "full", "reviewed"):
            issues += auto["history"]["issues"]
        if mode in ("ast+ci", "full", "reviewed"):
            issues += auto["ci"]["issues"]
            if mode != "reviewed" and not before:
                issues += ["unresolved_owner"]
        rows.append({"variant": mode, "project": project, "comparison": compare(edges, truth), "issues": issues})
    return rows


def recount(folder):
    manifest = _load(folder / "manifest.json")
    files = {path.stem for path in folder.glob("dev-*.json")}
    if files != set(CASES) or manifest["inputs"] != digest(CASES) or manifest["truth"] != digest(TRUTH):
        raise ValueError("missing or incompatible fixture")
    rows, reviews, store_bytes, elapsed, preparation, application = [], [], [], [], [], []
    for project in CASES:
        record = _load(folder / (project + ".json"))
        if record["manifest"] != digest(manifest) or record["checksum"] != digest(record["trial"]):
            raise ValueError("changed trial or manifest")
        trial = record["trial"]
        if trial["project"] != project or record["rows"] != _rows(trial):
            raise ValueError("incompatible measurement")
        rows.extend(record["rows"])
        reviews.append(trial["review"])
        store_bytes.append(trial["db_bytes"])
        elapsed.append(trial["reader_ms"])
        preparation.append(trial["preparation_ms"])
        application.append(trial["review_and_application_ms"])
    return {"variants": {variant: score([r for r in rows if r["variant"] == variant]) for variant in VARIANTS},
            "review": {"corrected": sum(r["corrections"] for r in reviews), "assigned": len(reviews),
                       "scripted_ms": sum(r["scripted_ms"] for r in reviews), "human_minutes": None,
                       "matched_after_apply": sum(review["claim"] == "prior" and review["state"] == (
                           "supported" if TRUTH[project][2] == "support" else "contested")
                           for project, review in zip(CASES, reviews, strict=True))},
            "reader_ms": elapsed, "preparation_ms": preparation, "review_and_application_ms": application,
            "db_bytes": store_bytes, "tokens": 0, "usd": 0}


def run(folder):
    folder.mkdir(parents=True, exist_ok=False)
    sources = [*sorted((ROOT / "continuum_next").glob("*.py")), Path(__file__),
               *[Path(__file__).with_name("cn_dependencies_" + suffix + ".py") for suffix in ("reader", "metrics")],
               ROOT / "artifacts/cn-next-01/plan.json"]
    manifest = {"schema": "cn.e2.raw/1", "variants": list(VARIANTS), "projects": list(CASES),
                "inputs": digest(CASES), "truth": digest(TRUTH),
                "runtime": {name: version(name) for name in ("tree-sitter", "tree-sitter-javascript",
                                                             "tree-sitter-typescript")},
                "node": subprocess.check_output(["node", "--version"], env=_environment()).decode().strip(),
                "git": _git(ROOT, "--version"), "python": sys.version, "level": "open diagnostic",
                "files": {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in sources}}
    _write(folder / "manifest.json", manifest)
    for project in CASES:
        with tempfile.TemporaryDirectory() as work:
            trial = _trial(Path(work), project)
        _write(folder / (project + ".json"), {"manifest": digest(manifest), "trial": trial,
                                            "checksum": digest(trial), "rows": _rows(trial)})
    result = recount(folder)
    _write(folder / "metrics.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--recount", action="store_true")
    args = parser.parse_args()
    print(canonical((recount if args.recount else run)(args.folder)))
