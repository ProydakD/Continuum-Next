"""Новый машинный прогон без ключа и без модельных запросов."""
from __future__ import annotations

from pathlib import Path
from time import perf_counter_ns

from .dialog import ACK, exchange, tokens
from .graph import card, context
from .plan import BYTES, blocks, graphs, load_plan, read
from .wire import canonical, digest, product, roundtrip, size


def compare_codecs(group):
    entire = context([card(i, r["graph"], r["graph"]["roots"], all_nodes=True) for i, r in enumerate(group, 1)])
    chosen = context([card(i, r["graph"], [r["target"]]) for i, r in enumerate(group, 1)])
    for extent, obj in (("full", entire), ("selected", chosen)):
        for codec in ("native", "compact", "161", "170", "170-rows"):
            start = perf_counter_ns()
            packet, restored, exact = roundtrip(obj, codec)
            yield dict(family=group[0]["family"], extent=extent, codec=codec, packet=packet, bytes=size(packet),
                       native_bytes=size(obj), input_hash=digest(obj), restored_hash=digest(restored), exact=exact,
                       processing_ms=(perf_counter_ns() - start) / 1e6)


def stock(row, budget, scenario):
    """Дополнительный прямой тест штатной assemble(...,fit_compact=True), без подмены бюджета."""
    product()
    from continuum_next.context import assemble

    graph = row["graph"]
    task = dict(id="focus", title="sample", objective="compare", status="active", revision=1,
                head=graph["snapshot"], result="", next_step="", updated_seq=1, version=graph["snapshot"],
                conclusions=graph["roots"] if scenario == "late" else [row["target"]])
    claims = [dict(id=node["id"], text=canonical(node), revision=1, state="supported", requires=node["requires"])
              for node in graph["nodes"]]
    packet = dict(task=task, claims=claims, evidence=[], attempts=[], experiments=[], verifications=[])
    request = dict(workspace="C", cursor=1, query=None, focus=task, version=graph["snapshot"], conditions=graph["scope"],
                   limit=1, max_bytes=budget, since=None, fit_compact=True)
    start = perf_counter_ns()
    try:
        response = assemble([packet], **request)
    except ValueError as exc:
        if budget != 1024 or "max_bytes must be" not in str(exc):
            raise
        response = {"error": str(exc)}
    return dict(family=row["family"], event=row["event"], scenario=scenario, budget=budget,
                request=request, request_bytes=size(request), response=response, response_bytes=size(response),
                processing_ms=(perf_counter_ns() - start) / 1e6)


def _record(path, rows):
    # Завершённые попытки неизменяемы при возобновлении. Не заменяем повреждённую запись.
    saved = read(path) if path.exists() and path.stat().st_size else []
    count = 0
    with path.open("a", encoding="utf-8", newline="\n") as out:
        for i, (assignment, operation) in enumerate(rows):
            count += 1
            if i < len(saved):
                record = saved[i]
                if record["assignment"] != assignment or digest(record["trace"]) != record["digest"]:
                    raise ValueError(f"{path}:{i + 1} исходная запись не соответствует плану")
                continue
            trace = operation()
            out.write(canonical(dict(assignment=assignment, trace=trace, digest=digest(trace))) + "\n")
            out.flush()
    if count < len(saved):
        raise ValueError("Лишние записи вне плана")


def run(split):
    path = Path("raw") / f"{split}_c"
    path.mkdir(parents=True, exist_ok=True)
    assignments = load_plan(split)
    rows = graphs(split)
    product()
    tokens(ACK)
    _record(path / "machines.jsonl", (
        (a, lambda a=a, batch=batch: exchange(batch, a["arm"], ACK, a["scenario"], a["budget"], a["unit"]).trace())
        for a, batch in assignments))
    _record(path / "codecs.jsonl", (
        (dict(family=group[0]["family"], input_hash=digest(group)), lambda group=group: list(compare_codecs(group)))
        for group in blocks(rows)))
    _record(path / "stock.jsonl", (
        (dict(family=r["family"], event=r["event"], input_hash=digest(r)),
         lambda r=r: [stock(r, b, mode) for mode in ("late", "known") for b in BYTES]) for r in rows))
