"""Один блок одной версии. Ни ключ, ни сверка с полным обходом сюда не поступают."""
import inspect
from time import perf_counter_ns

from .clients import CLIENTS, CODE, GRAPH, canonical, capture, diff, digest, execute, guard, scope, touches
from .recovery import PACKS, covers, optimize, stock_plan

CONTROLS = ("full", "stock", "graph", "literal", "receipt100", "paths", "basis")
ARMS = (*CONTROLS, "joint", "identical_full", "blind", "bad")
PHASES = ("baseline", "record", "measure", "select", "plan", "run", "check")
LITERALS = {name: inspect.getsource(fn) for name, fn in CLIENTS.items()}
VERSION = digest(CODE)
CONDITIONS = "local/projected-json/1"


def select(arm, changes, receipts):
    if arm in {"full", "identical_full", "blind"}:
        return list(CLIENTS)
    if arm == "bad":
        return []
    if arm == "literal":
        return [name for name, source in LITERALS.items()
                if any(f'"{p[0]}"' in source or f"'{p[0]}'" in source for p in changes)]
    if arm in {"joint", "paths", "receipt100"}:
        return [name for name, row in receipts.items() if touches(row["reads"], changes)]
    return [name for name in CLIENTS
            if touches([("items", i) for i in GRAPH[name]], changes)]


def check_payload(page):
    return (set(page) == {"items"} and isinstance(page["items"], list) and len(page["items"]) == 4
            and all(isinstance(item, dict) and set(item) == {"slot", "value"} and item["slot"] == i
                    for i, item in enumerate(page["items"])))


def run_block(record, arm, observe, scratch, *, fault=None, technical_retry=False):
    if arm not in ARMS:
        raise ValueError(arm)
    stamps = [perf_counter_ns()]
    before = observe(record, "before")
    baseline = {name: execute(name, before)[0] for name in CLIENTS}
    stamps.append(perf_counter_ns())

    origin = scope(record, before, CONDITIONS)
    receipts, reasons = {}, []
    if arm in {"joint", "paths", "receipt100"}:
        mode = "receipt100" if arm == "receipt100" else "paths"
        receipts, reasons = capture(before, origin, mode, baseline)
        if fault == "empty_read":
            receipts["cell0"]["reads"] = []
        if fault == "snapshot":
            receipts["cell0"]["origin"] = dict(origin, snapshot="stale")
        if fault == "unknown":
            receipts["unknown"] = {}
        if fault == "nontransparent":
            reasons.append("nontransparent:route")
    stamps.append(perf_counter_ns())

    after = observe(record, "after")
    new_scope = dict(origin, version=record["new_sha"], snapshot=digest(after))
    if fault == "environment":
        new_scope["conditions"] = "alien"
    target = (VERSION, digest(new_scope))
    stamps.append(perf_counter_ns())

    changes = []
    if arm not in {"full", "identical_full", "blind", "bad"}:
        if fault == "lost_event":
            reasons.append("lost_event")
        elif not check_payload(before) or not check_payload(after):
            reasons.append("schema")
        elif origin["conditions"] != new_scope["conditions"]:
            reasons.append("environment")
        elif not origin["version"] or not new_scope["version"]:
            reasons.append("unknown_version")
        else:
            changes = list(diff(before, after))
        if arm in {"joint", "paths", "receipt100"}:
            violation = guard(receipts, origin, legacy=arm == "receipt100")
            if violation:
                reasons.append(violation)
    goals = list(CLIENTS) if reasons else select(arm, changes, receipts)
    stamps.append(perf_counter_ns())

    if reasons or arm in {"full", "identical_full", "blind"}:
        plan = dict(chosen=["all"])
    elif arm == "stock":
        plan = stock_plan(goals, digest(origin), target, scratch)
    elif arm in {"joint", "basis"}:
        plan = optimize(goals, target)
    else:
        plan = dict(chosen=["one." + name for name in goals])
    if fault == "incomplete":
        plan["chosen"] = []
    if not covers(goals, plan["chosen"]):
        reasons.append("incomplete_plan")
    if technical_retry:
        # Повторяем весь метод, включая планирование; исполняем всех клиентов.
        reasons.append("technical_retry")
    jobs = ["all"] if reasons else plan["chosen"]
    stamps.append(perf_counter_ns())

    # Все результаты одной координаты. Повторный запуск общего пакета не нужен.
    fresh = {}
    for job in jobs:
        for name in PACKS[job]:
            if name not in fresh:
                fresh[name] = execute(name, after)[0]
    stamps.append(perf_counter_ns())

    if not set(goals) <= fresh.keys() or (reasons and fresh.keys() != CLIENTS.keys()):
        raise RuntimeError("uncovered job")
    final = baseline | fresh
    actions, request_only = {}, []
    for name, previous in baseline.items():
        current = final[name]
        same = (canonical(previous["value"]) == canonical(current["value"])
                and previous["error"] == current["error"] and previous["writes"] == current["writes"])
        actions[name] = "preserve" if same and not current["error"] else "invalidate"
        if same and current["requests"] != previous["requests"]:
            request_only.append(name)
    if digest(after) != new_scope["snapshot"] or digest(before) != origin["snapshot"]:
        raise RuntimeError("snapshot changed during validation")
    stamps.append(perf_counter_ns())

    phases = {name: (b - a) / 1e6 for name, a, b in zip(PHASES, stamps[:-1], stamps[1:], strict=True)}
    evidence = dict(origin=origin, new_scope=new_scope, baseline=baseline, before=before, after=after,
                    receipts=receipts, goals=goals, changes=changes, plan=plan, jobs=jobs, fresh=fresh,
                    fallback=reasons, actions=actions, request_only=request_only)
    metrics = dict(phases_ms=phases, elapsed_ms=(stamps[-1] - stamps[0]) / 1e6,
                   setup_ms=phases["baseline"] + phases["record"], supplier_calls=2,
                   probe_calls=2 * len(record["inputs"]), client_before=len(baseline),
                   client_instrumented=len(receipts), client_after=len(fresh), packs=len(jobs),
                   input_bytes=len(canonical(record["inputs"]).encode()) * 2,
                   output_bytes=len(canonical(before).encode()) + len(canonical(after).encode()),
                   tokens=None, tokens_reason="no_model")
    return evidence, metrics
