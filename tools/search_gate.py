"""Перечитать comparison-02 и контроль 2.3 без модели и без рабочего профиля."""
from __future__ import annotations

import json
import platform
import tempfile
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from continuum_next import Store
from continuum_next.ledger import canonical
from experiments.comparison import _publish
from tools.benchmark_search import _record, rank_metrics, _timings

ROOT = Path(__file__).resolve().parents[1]
BUDGET = 24576


def measure(store, workspace, query, target, warning, local):
    args = dict(semantic=True, max_bytes=BUDGET, limit=5, page="first")
    ranks = []
    sizes = []
    times = []
    scans = []
    while True:
        start = perf_counter_ns()
        page = store.context(query, workspace, **args)
        mid = perf_counter_ns()
        replay = store.context(query, workspace, full_scan=True, **args)
        scans.append((perf_counter_ns() - mid) / 1e6)
        times.append((mid - start) / 1e6)
        sizes.append(len(canonical(page).encode()))
        if page != replay or sizes[-1] > BUDGET:
            raise ValueError("index/replay or byte limit")
        for card in page["matches"]:
            task = card["task_id"]
            if task not in local or task in ranks:
                raise ValueError("workspace leak or repeated match")
            ranks.append(task)
        if not page["next_page"]:
            break
        args["page"] = page["next_page"]

    args["page"] = "first"
    safe = store.context(query, workspace, for_use=True, **args)
    if safe != store.context(query, workspace, full_scan=True, for_use=True, **args):
        raise ValueError("for_use differs from replay")
    if [row["task_id"] for row in safe["matches"]] != ranks[:5]:
        raise ValueError("for_use changed first five or insufficient budget")
    rank = ranks.index(target) + 1 if target in ranks else None
    hit = rank is not None and rank <= 5
    card = safe["matches"][rank - 1] if hit else None
    claim = card["claims"][0] if hit and card["claims"] else {}
    action = claim.get("action")
    if warning and action == "use":
        raise ValueError("stale target promoted to use")
    return dict(rank=rank, expected=target is not None, warning=warning, action5=action,
                complete5=bool(card and not card["truncated"] and claim.get("evidence")),
                empty=not ranks, pages=len(times), first_bytes=sizes[0], all_bytes=sum(sizes),
                first_ms=round(times[0], 3), scan_ms=round(scans[0], 3), all_ms=round(sum(times), 3))


def summary(rows):
    positives = {k: v["rank"] for k, v in rows.items() if v["expected"]}
    values = list(rows.values())
    top = {k: r if r and r <= 5 else None for k, r in positives.items()}
    return {**rank_metrics(top), "hits_all": sum(bool(r) for r in positives.values()),
            "empty": sum(v["empty"] for v in values),
            "irrelevant_first": sum(not v["empty"] and v["rank"] != 1 for v in values),
            "false_positive": sum(not v["empty"] and not v["expected"] for v in values),
            "missing_warnings5": [k for k, v in rows.items() if v["warning"] and v["action5"] != "recheck"],
            "complete5": sum(v["complete5"] for v in values),
            "use5": sum(v["action5"] == "use" for v in values),
            **{k: sum(v[k] for v in values) for k in ("first_bytes", "all_bytes", "pages")},
            **{k: _timings([v[k] for v in values]) for k in ("first_ms", "scan_ms", "all_ms")},
            "cases": rows}


def run():
    archive = (ROOT / "artifacts/comparison-02/plan.json").read_bytes()
    control = (ROOT / "examples/search-gate-23.json").read_bytes()
    plan = json.loads(archive)
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "study.sqlite", actor="pilot")
        ids = {n["id"]: _publish(store, n) for n in plan["notes"]}
        reader = Store(store.path, actor="reader", scope="demo")

        def diagnostic(case, suffix=""):
            return measure(reader, "demo", case["query"] + suffix, ids[case["target"]],
                           case["expected"]["repeat"], set(ids.values()))

        opened = {case["id"]: diagnostic(case) for case in plan["cases"]}
        chair = next(c for c in plan["cases"] if c["id"] == "schema2")
        variants = {x: diagnostic(chair, " " + x) for x in ("bookingId", "booking_id", "booking-id")}
        projects = json.loads(control)["projects"]
        records = {ws: {source: (_record(store, source, title, note, ws, changed=changed)[0], changed)
                        for source, title, note, changed in project["records"]}
                   for ws, project in projects.items()}
        fresh = {}
        for ws, project in projects.items():
            local = {task for task, _ in records[ws].values()}
            for i, (query, source) in enumerate(project["queries"]):
                task, warning = records[ws][source] if source else (None, False)
                fresh[f"{ws}/{i}"] = measure(store, ws, query, task, warning, local)
        return dict(python=platform.python_version(), plan_sha256=sha256(archive).hexdigest(),
                    gate_sha256=sha256(control).hexdigest(), search_sha256=sha256(
                        (ROOT / "continuum_next/search.py").read_bytes()).hexdigest(),
                    diagnostic=summary(opened), variants=variants, control=summary(fresh))


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
