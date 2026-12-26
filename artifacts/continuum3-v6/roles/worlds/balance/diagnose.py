"""Однопроцессная сверка нового проекта со спецификацией и независимым oracle."""

import argparse
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

from scenario import CELLS, SEED, SIZE, SIZES, generate

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from experiments.continuum3_v6.oracle.retrieval import certificate, judge


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def emit(handle, obj):
    handle.write(canonical(obj) + b"\n")


def flip(key):
    return key[::-1]


def transform(events):
    # Инволюция: меняем местами независимых соседей. Границы срезов чётные.
    result = []
    for pos in range(0, len(events), 2):
        a, b = events[pos:pos + 2]
        if a["id"] not in b["requires"] and b["id"] not in a["requires"]:
            a, b = b, a
        for e in (a, b):
            result.append(dict(e, id=flip(e["id"]), run=flip(e["run"]),
                               requires=[flip(key) for key in e["requires"]]))
    return result


def causal(events):
    seen = set()
    for e in events:
        check(e["id"] not in seen and all(ref in seen for ref in e["requires"]), "invalid DAG")
        seen.add(e["id"])


def stream_sha(lines):
    h = sha256()
    for line in lines:
        h.update(line)
    return h.hexdigest()


def certify(events, transformed, spec, panel, n):
    query = spec["query"]
    # Считаем каждый префикс заново. Полный сертификат длинной истории не обрезается.
    proof = certificate(events[:n], query)
    twin = certificate(transformed[:n], query)
    recovered = sorted(sorted(flip(k) for k in solution) for solution in twin["solutions"])
    check(recovered == proof["solutions"], "permutation changed minimal sets")
    check({flip(k) for k in twin["supports"]} == set(proof["supports"]), "permutation changed roots")
    check({flip(k) for k in twin["rejected"]} == set(proof["rejected"]), "permutation changed rejects")
    # Контроль только по заранее встроенным событиям, не поисковик и не решатель.
    planned = [p for group in spec["groups"] for p in group["roots"] if p < n]
    valid = next(group for group in spec["groups"] if group["kind"] == "valid")
    expected = [p for p in valid["roots"] if p < n and panel == "main"]
    check({events[p]["id"] for p in expected} == set(proof["supports"]), "unplanned valid roots")
    check(len(planned) == len(proof["rejected"]) + len(expected), "unplanned root candidates")
    # Все 4 корня одной ветви либо целиком попали в срез, либо целиком вне его.
    check(len(proof["solutions"]) == (4 if expected else 0), "unexpected alternatives")
    refused = judge(proof, dict(status="abstain", records=[]))
    check(refused["success"] == (not expected), "refusal mismatch")
    sizes = []
    for solution in proof["solutions"]:
        result = judge(proof, dict(status="ok", records=[proof["records"][k] for k in solution]))
        check(result["success"], "invalid or oversized certificate")
        sizes.append(result["bytes"])

    def literal(positions):
        return sum(events[p]["text"] == query["text"] for p in positions)

    check(literal(planned) * 2 == len(planned), "lexical skew across exact paths")
    check(literal(expected) * 2 == len(expected), "lexical skew among sufficient roots")
    if n == SIZE:
        check(set(proof["rejected"][key]["reason"] for key in proof["rejected"])
              == {"context", "missing_or_inactive"}, "missing hard negative")
        if expected and query["need"] == 2:
            check(len(set(events[p]["run"] for p in expected)) == 2, "independence fixture")
    return dict(n=n, matching=len(planned), literal=literal(planned), valid=len(expected),
                valid_literal=literal(expected), refused=refused["success"], solution_count=len(sizes),
                max_bytes=max(sizes, default=0), certificate_sha256=digest(proof),
                inverted_sha256=digest(recovered), solutions_sha256=digest(proof["solutions"]))


def run_project(index, registry, trace):
    project, events, specs = generate(index)
    causal(events)
    transformed = transform(events)
    causal(transformed)
    check(transform(transformed) == events, "not reversible")
    lines = [canonical(e) + b"\n" for e in events]
    base_hash = stream_sha(lines)
    jobs = []
    for spec in specs:
        original = next(g for g in spec["groups"] if g["kind"] == "valid")
        pivot = original["first"]
        check(events[pivot]["active"], "inactive primary pivot")
        check(3 * pivot // SIZE == spec["region"], "pivot region")
        for panel in ("main", "guard"):
            if panel == "guard":
                lines[pivot] = canonical(dict(events[pivot], active=False)) + b"\n"
            stream_hash = base_hash if panel == "main" else stream_sha(lines)
            lines[pivot] = canonical(events[pivot]) + b"\n"
            entry = dict(project=project, index=index, case=spec[panel], cell=spec["cell"],
                         pair=spec["pair"], panel=panel, query=spec["query"], stream_sha256=stream_hash)
            emit(registry, entry)
            jobs.append((spec, entry, pivot))
    registry.flush()
    results = []
    for spec, entry, pivot in jobs:
        snapshot, mirror = events, transformed
        if entry["panel"] == "guard":
            snapshot = events.copy()
            snapshot[pivot] = dict(events[pivot], active=False)
            # active не меняет порядок и связи; применяем тот же отзыв в зеркале.
            mirror = transformed.copy()
            location = next(i for i, row in enumerate(mirror) if row["id"] == flip(events[pivot]["id"]))
            mirror[location] = dict(mirror[location], active=False)
            check(snapshot != events and sum(a != b for a, b in zip(snapshot, events)) == 1, "delta")
        slices = [certify(snapshot, mirror, spec, entry["panel"], n) for n in SIZES]
        record = dict(case=entry["case"], project=project, cell=entry["cell"], panel=entry["panel"],
                      pivot=pivot + 1, region=spec["region"], slices=slices)
        emit(trace, record)
        results.append(record)
    return results


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    with (out / "assignments.jsonl").open("xb") as registry, (out / "observations.jsonl").open("xb") as trace:
        for index in range(3):
            rows.extend(run_project(index, registry, trace))
    main = [row for row in rows if row["panel"] == "main"]
    for cell in CELLS:
        check(sorted(x["region"] for x in main if x["cell"] == cell) == [0, 1, 2], "rotation")
    panels = {}
    for panel in ("main", "guard"):
        panel_rows = [row for row in rows if row["panel"] == panel]
        counts = {}
        for j, n in enumerate(SIZES):
            profiles = [row["slices"][j] for row in panel_rows]
            counts[str(n)] = dict(sufficient=sum(p["solution_count"] > 0 for p in profiles),
                                  abstain=sum(p["refused"] for p in profiles),
                                  matching=sum(p["matching"] for p in profiles),
                                  literal=sum(p["literal"] for p in profiles),
                                  valid=sum(p["valid"] for p in profiles),
                                  valid_literal=sum(p["valid_literal"] for p in profiles),
                                  solutions=sum(p["solution_count"] for p in profiles))
        panels[panel] = counts
    summary = dict(schema="V-balance/1", seed=SEED, projects=3, pairs=len(main),
                   regions=dict(Counter(row["region"] for row in main)), panels=panels,
                   max_bytes=max(x["slices"][-1]["max_bytes"] for x in rows),
                   originals=len(rows) * len(SIZES), permutations=len(rows) * len(SIZES),
                   sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob("*.jsonl"))})
    (out / "summary.json").write_bytes(canonical(summary) + b"\n")
    print(canonical(summary).decode())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    run(cli.parse_args().out)
