"""Сравнить подсказки с ручной разметкой. Автоматическая публикация исключена."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from hashlib import sha256
from pathlib import Path
from time import perf_counter

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_next import Store
from continuum_next.ledger import canonical, identifier, unique_fields
from continuum_next.suggestions import suggest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples/suggestions-benchmark.json"


def _labels(case: dict, preview: dict) -> list:
    labels, created = [], {}
    for candidate in preview["candidates"]:
        signal = case["signals"][candidate["signal"]]
        if any(candidate[field] != signal[field] for field in ("source", "conditions")):
            raise ValueError("изменились источник или условия")
        for entry in candidate["entries"]:
            if entry["kind"] == "claim":
                created[entry["id"]] = "new:" + entry.get("test", entry["text"])
        entry = candidate["entries"][-1]
        if entry["kind"] == "claim":
            targets = entry["requires"]
        elif entry["kind"] == "attempt":
            targets = entry["hypotheses"]
        else:
            if (candidate["type"] == "counterexample") != (entry["stance"] == "contradicts"):
                raise ValueError("тип предложения не соответствует позиции наблюдения")
            targets = [entry["claim"]]
        labels.append([candidate["signal"], candidate["type"], sorted(created.get(k, k) for k in targets)])
    return sorted(labels)


def score(case: dict, labels: list) -> dict:
    """Результат одной передачи. Индекс сигнала отделяет ошибку отбора от ошибки связи."""
    gold = {i: (kind, set(ids)) for i, kind, ids in case["manual"]}
    got = {i: (kind, set(ids)) for i, kind, ids in labels}
    repeat = got.keys() & set(case.get("duplicates", []))
    common = got.keys() & gold.keys()
    return {
        "missed_bases": len(gold.keys() - got.keys()),
        "wrong_types": sum(got[i][0] != gold[i][0] for i in common),
        "false_links": sum(len(got[i][1] - gold[i][1]) for i in common),
        "missing_links": sum(len(gold[i][1] - got[i][1]) for i in common),
        "duplicates": len(repeat) + len(labels) - len(got),
        "extra": len(got.keys() - gold.keys() - repeat),
    }


def _review(store: Store, task: str, case: dict, labels: list, warnings: list) -> dict:
    print(case["topic"], "\n", canonical(case["signals"]), "\n", canonical(labels), file=sys.stderr)
    if warnings:
        print("Проверьте:", canonical(warnings), file=sys.stderr)
    print("Enter — принять; e — связать проверку с другим ID:", file=sys.stderr, flush=True)
    started = perf_counter()
    answer = input().strip().lower()
    reviewed = perf_counter() - started
    correction = rerun = 0.0
    edits = {}
    if answer == "e":
        print('Введите привязки вида {"0":"id"}:', file=sys.stderr, flush=True)
        started = perf_counter()
        edits = json.loads(input(), object_pairs_hook=unique_fields)
        correction = perf_counter() - started
        signals = [dict(s) for s in case["signals"]]
        if not isinstance(edits, dict) or not edits or edits.keys() - {str(i) for i in range(len(signals))}:
            raise ValueError("нужны корректные индексы сигналов")
        for index, key in edits.items():
            signals[int(index)]["claim"] = identifier(key)
        started = perf_counter()
        preview = suggest(store, task, signals)
        rerun = (perf_counter() - started) * 1000
        labels = _labels(case, preview)
        print("После привязки:", canonical(labels), file=sys.stderr)
    elif answer:
        raise ValueError("ожидается Enter или e")
    return {"review_seconds": round(reviewed, 3), "correction_seconds": round(correction, 3),
            "bindings": edits, "rerun_ms": round(rerun, 3),
            "final_labels": labels, "corrected_exact": not any(score(case, labels).values())}


def run(reviewer: str | None = None) -> dict:
    raw = FIXTURE.read_bytes()
    fixture = json.loads(raw)
    trials = []
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "suggestions.db", actor="pilot")
        key = store.create_task("Экспорт", "Проверка", "Передача", version=fixture["version"])["id"]
        store.claim_task(key, expected_revision=1)
        store.checkpoint_task(key, "Сверить", "Исходная разметка", expected_revision=2, entries=fixture["entries"])
        before = store.audit()
        if reviewer:
            print("Записи задачи:", canonical(fixture["entries"]), file=sys.stderr)
        for case in fixture["cases"]:
            start = perf_counter()
            preview = suggest(store, key, case["signals"])
            elapsed = (perf_counter() - start) * 1000
            labels = _labels(case, preview)
            warnings = [[item["signal"], item["warning"]]
                        for item in preview["candidates"] + preview["skipped"] if "warning" in item]
            trials.append({"topic": case["topic"], "labels": labels, "errors": score(case, labels),
                           "generation_ms": round(elapsed, 3), "warnings": warnings,
                           **(_review(store, key, case, labels, warnings) if reviewer else {})})
        if before != store.audit():
            raise RuntimeError("просмотр изменил журнал")
    return {
        "schema": "continuum.handoff-comparison/1", "fixture_sha256": sha256(raw).hexdigest(),
        "suggestions_sha256": sha256((ROOT / "continuum_next/suggestions.py").read_bytes()).hexdigest(),
        "receipts_sha256": sha256((ROOT / "continuum_next/receipts.py").read_bytes()).hexdigest(),
        "node_junit_sha256": sha256((ROOT / "continuum_next/node_junit.py").read_bytes()).hexdigest(),
        "cases": len(trials), "signals": sum(len(case["signals"]) for case in fixture["cases"]),
        "manual": sum(len(case["manual"]) for case in fixture["cases"]),
        "proposed": sum(len(row["labels"]) for row in trials), "published": 0,
        "exact": sum(not any(t["errors"].values()) for t in trials),
        "errors": {k: sum(t["errors"][k] for t in trials) for k in trials[0]["errors"]},
        "generation_ms": round(sum(t["generation_ms"] for t in trials), 3),
        "reviewer": reviewer,
        "review_seconds": round(sum(t["review_seconds"] for t in trials), 3) if reviewer else None,
        "correction_seconds": round(sum(t["correction_seconds"] for t in trials), 3) if reviewer else None,
        "corrected_exact": sum(t["corrected_exact"] for t in trials) if reviewer else None,
        "trials": trials,
    }


def main() -> None:
    for channel in (sys.stdout, sys.stderr):
        if hasattr(channel, "reconfigure"):
            channel.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", choices=("human", "agent"), help="замерить чтение и исправление привязок")
    parser.add_argument("--out", type=Path, help="записать результат в новый JSON-файл")
    args = parser.parse_args()
    report = run(args.review)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8", newline="\n") as out:
            out.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
