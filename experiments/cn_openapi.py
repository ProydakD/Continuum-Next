"""Локальная диагностика E1 на искусственных схемах. Не измеряет действия агента."""
from __future__ import annotations

import argparse
import json
import platform
import tempfile
from hashlib import sha256
from itertools import product
from pathlib import Path
from time import perf_counter_ns

from continuum_next.ledger import canonical
from continuum_next.openapi import ALGORITHM
from continuum_next.watch import Watch


OPERATION = "GET /stock 200 application/json"
COUNT = dict(type="integer", minimum=0)


def _object(props):
    return dict(type="object", required=list(props), properties=props)


def _document(fields):
    body = _object({"warehouse": _object({"bins": _object(fields)})})
    response = dict(description="OK", content={"application/json": dict(schema=body)})
    return dict(openapi="3.1.0", info=dict(title="Local", version="1"),
                paths={"/stock": {"get": {"responses": {"200": response}}}})


def _spec(name, assertion="nonnegative_integer", path="stock.json"):
    return dict(kind="openapi", path=path, conditions="local", source=f"{name}:{assertion}",
                operation=OPERATION, property=["warehouse", "bins", name], assertion=assertion)


def _batch(root, fields, sources):
    (root / "stock.json").write_bytes(canonical(_document(fields)).encode())
    return Watch.preview(root, dict(workspace="lab", sources=sources))


def _scale(root):
    fields = {f"place{i}": COUNT for i in range(96)}
    watch = _batch(root, fields, [_spec(name) for name in fields])
    records = []
    for phase in ("cold", "warm", "single_change", "broken_document"):
        if phase == "single_change":
            fields["place61"] = dict(type="string")
            (root / "stock.json").write_bytes(canonical(_document(fields)).encode())
        if phase == "broken_document":
            (root / "stock.json").write_bytes(b"{")
        started = perf_counter_ns()
        signals = watch.observe()
        elapsed = perf_counter_ns() - started
        records.append(dict(phase=phase, elapsed_ns=elapsed, **watch.stats,
                            file_sha256=signals[0]["file_sha256"],
                            measured=sum(r["state"] == "measured" for r in signals),
                            signal_sha256=sha256(canonical(signals).encode()).hexdigest()))
    return records


def _intervals(root):
    # Все границы конечны и лежат в [-2, 2]. Множество допустимых целых перечислимо полностью.
    endpoints = [-2, -1, -0.5, 0, 0.5, 1, 2]
    mismatches = []
    total = positives = empty = reads = 0
    for left, right, enum in product((False, True), (False, True), (None, [-2, 1], [0, 1, 2])):
        fields, specs, expected = {}, [], []
        for i, (low, high) in enumerate(product(endpoints, repeat=2)):
            name = f"field{i}"
            node = {"type": "integer", "exclusiveMinimum" if left else "minimum": low,
                    "exclusiveMaximum" if right else "maximum": high}
            if enum is not None:
                node["enum"] = enum
            fields[name] = node
            allowed = [x for x in range(-2, 3) if (x > low if left else x >= low)
                       and (x < high if right else x <= high) and (enum is None or x in enum)]
            empty += not allowed
            for assertion, guaranteed in (("nonnegative_integer", all(x >= 0 for x in allowed)),
                                          ("positive_integer", all(x > 0 for x in allowed)),
                                          ("zero_allowed", 0 in allowed), ("zero_forbidden", 0 not in allowed)):
                specs.append(_spec(name, assertion))
                expected.append(bool(allowed) and guaranteed)
        watch = _batch(root, fields, specs)
        for spec, truth, result in zip(specs, expected, watch.observe(), strict=True):
            total += 1
            positives += truth
            if (result["state"] == "measured") != truth:
                mismatches.append(dict(node=fields[spec["property"][-1]], assertion=spec["assertion"],
                                       expected=truth, actual=result["state"], reason=result["reason"]))
        reads += watch.stats["physical_reads"]
    return dict(intervals=total // 4, empty_intervals=empty, observations=total, proofs_expected=positives,
                mismatches=mismatches, physical_reads=reads)


def _coverage(root):
    # Во всех положительных случаях оба обязательных поля имеют неотрицательные целые значения.
    # Соседний источник явно разрешён побайтово, но резолвер не обходит границу своего документа.
    (root / "separate.json").write_bytes(canonical(COUNT).encode())
    cases = [
        ("strengthen", dict(type="integer", minimum=2), True),
        ("finite", dict(type="integer", enum=[1, 3]), True),
        ("annotation", dict(COUNT, description="stock"), True),
        ("oas30", dict(COUNT, nullable=False), True),
        ("allOf", dict(allOf=[dict(type="integer"), dict(minimum=0)]), True),
        ("anyOf", dict(anyOf=[COUNT, dict(type="integer", minimum=1)]), True),
        ("oneOf", dict(oneOf=[dict(enum=[0]), dict(type="integer", minimum=1)]), True),
        ("const", dict(const=0), True),
        ("multipleOf", dict(COUNT, multipleOf=2), True),
        ("cross_file", {"$ref": "separate.json"}, True),
        ("yaml", COUNT, True),
        ("nullable", dict(type=["integer", "null"], minimum=0), False),
        ("weaken", dict(type="integer", minimum=-1), False),
        ("missing_ref", {"$ref": "#/components/schemas/Absent"}, False),
    ]
    results = []
    for name, leaf, proof in cases:
        doc = _document(dict(stock=leaf, control=COUNT))
        if name == "oas30":
            doc["openapi"] = "3.0.3"
        path = root / ("stock.yaml" if name == "yaml" else "stock.json")
        if name == "yaml":
            payload = "".join(f"{key}: {canonical(value)}\n" for key, value in doc.items())
        else:
            payload = canonical(doc)
        path.write_bytes(payload.encode())
        sources = [_spec(k, path=path.name) for k in ("stock", "control")]
        sources.append(dict(kind="file", path="separate.json", source="other", conditions="local"))
        watch = Watch.preview(root, dict(workspace="lab", sources=sources))
        observed = watch.observe()
        for row, expected in zip(observed[:2], (proof, True), strict=True):
            results.append(dict(case=name, source=row["source"], proof_expected=expected, state=row["state"],
                                reason=row["reason"], boundary=row["boundary"], file_sha256=row["file_sha256"]))
    positives = sum(r["proof_expected"] for r in results)
    return dict(positive=positives, negative=len(results) - positives,
                unnecessary_refusals=sum(r["proof_expected"] and r["state"] != "measured" for r in results),
                false_permissions=sum(not r["proof_expected"] and r["state"] == "measured" for r in results),
                rows=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Новый JSON-файл; без аргумента — stdout")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    files = ("experiments/cn_openapi.py", "continuum_next/openapi.py", "continuum_next/watch.py")
    code = {name: sha256((repo / name).read_bytes()).hexdigest() for name in files}
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        report = dict(schema="cn.openapi.diagnostic/1", algorithm=ALGORITHM, python=platform.python_version(),
                      code_sha256=code, scale=_scale(root), intervals=_intervals(root), coverage=_coverage(root))
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(payload + "\n")
    else:
        print(payload)
    return int(bool(report["intervals"]["mismatches"] or report["coverage"]["false_permissions"]))


if __name__ == "__main__":
    raise SystemExit(main())
