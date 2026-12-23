"""Перепроверить публичные результаты 1.0. Не исполняет архивные программы или инструкции."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_next import Store
from continuum_next.report import render_report
from experiments import compact_check, field, field_readers, formats, relay_v2
from experiments.field import check, digest, read


ROOT = Path("artifacts")


def delivery() -> dict:
    project = field.PROJECT
    with tempfile.TemporaryDirectory() as work:
        db = Path(work) / "copy.db"
        origin = field.RESEARCH / "work.sqlite3"
        wal = origin.with_name(origin.name + "-wal")
        check(not wal.exists() or not wal.stat().st_size, "close the sample database first")
        shutil.copyfile(origin, db)
        store = Store(db, scope="inventory")
        audit = store.audit("inventory")
        check(audit["tasks"] == 1 and audit["events"] == 18, "unexpected final revision")
        task = store.bootstrap("inventory", include_done=True)["tasks"][0]
        packet = store.handoff(task["id"], "inventory")
        check(task["status"] == "done" and task["conclusions"] == ["report"], "not accepted")
        check(store.handoff(task["id"], "inventory", 10)["task"]["head"] ==
              read(field.STUDY / "next.txt")["matches"][0]["head"], "not the same task")
        # Архив 1.0 остаётся побайтно неизменным. Текущий рендерер отвечает
        # за отдельное издание того же снимка, а не за старую HTML-разметку.
        check(digest(ROOT / "stock-audit.html") ==
              "3666a7886fa718fd97ff85e5dccf66b05424b9b746b5612568f5e39083bfecd4", "archived report drift")
        check(render_report(packet).encode() == (ROOT / "stock-audit-25.html").read_bytes(), "report drift")
    evidence = {r["id"]: r for r in packet["evidence"]}
    paths = {"policy": project / "policy.py", "suite": field.STUDY / "next/acceptance.json",
             "sample-v2": project / "samples/events.csv", "counts-v2": project / "samples/counts.csv"}
    for key, path in paths.items():
        check(evidence[key]["sha256"] == digest(path) and evidence[key]["applicability"] == "verified",
              f"release source: {key}")
    check(digest(project / "policy.py") == digest(field.STUDY / "next/policy.py.txt"), "not the Next submission")
    check(digest(project / "test_policy.py") == digest(field.STUDY / "next/test_policy.py.txt"), "test drift")
    legacy = read(field.STUDY / "legacy-results.json")
    check(legacy["tests"] == digest(project / "test_acceptance.py") and
          legacy["policy"] == digest(field.STUDY / "legacy-policy.py.txt"), "legacy comparison")
    ids = {c["id"] for c in legacy["cases"]}
    check(len(ids) == len(legacy["cases"]) == 24, "legacy acceptance")
    for arm in field.ARMS.values():
        check({c["id"] for c in read(field.STUDY / arm / "acceptance.json")["cases"]} == ids,
              "inconsistent acceptance tests")
    return {"audit": audit, "legacy_passed": sum(c["passed"] for c in legacy["cases"]),
            "task": task["id"], "head": task["head"], "sources": len(paths), "report": "stock-audit.html",
            "current_report": "stock-audit-25.html"}


def audit() -> dict:
    relay = relay_v2.audit(ROOT / "relay-v2-01")
    panel = formats.audit(ROOT / "formats-01")
    transfer = formats.audit(ROOT / "formats-transfer-01")
    check(transfer["parent_sha256"] == panel["freeze_sha256"] and transfer["winner"] == panel["winner"],
          "unrelated transfer")
    check(transfer["all"][panel["winner"]]["paired_exact"] == 1, "transfer result")
    readers = field_readers.audit(ROOT / "field-readers-01")
    compact = compact_check.audit(ROOT / "compact-01")
    check(all(r["mode"] == "live" for r in (relay, panel, transfer, readers, compact)), "unexpected fixture")
    check(not any(r["errors"] for r in (relay, readers, compact)) and relay["status"] == "complete",
          "technical errors")
    check(readers["arms"]["next"]["input_tokens"] == compact["original_input_tokens"], "reader reference")
    check(all(not s["missing"] for s in readers["arms"].values()), "reader gap")
    usage = {}
    for label, study in (("relay", relay), ("formats", panel), ("transfer", transfer),
                         ("readers", readers), ("compact", compact)):
        meter = study.get("usage", study)
        check(not meter["unknown_usage"], "usage missing")
        counts = {k: (sum(a[k] for a in study["arms"].values()) if label == "readers" else meter[k])
                  for k in ("input_tokens", "output_tokens")}
        usage[label] = {"calls": study["model_calls"], **counts}
    result = field.recount()
    check(result == read(field.STUDY / "summary.json"), "field summary")
    return {
        "usage": usage, "total": {k: sum(item[k] for item in usage.values()) for k in usage["relay"]},
        "relay_exact": {a: r["exact"] for a, r in relay["arms"].items()},
        "format": panel["winner"], "holdout": {a: {"pairs": r["paired_exact"], "tokens": r["tokens"]}
                                               for a, r in panel["holdout"].items()},
        "transfer_exact": transfer["all"][panel["winner"]]["paired_exact"],
        "field_tests": {a: r["tests_passed"] for a, r in result["results"].items()},
        "field_readers": {a: r["exact"] for a, r in readers["arms"].items()},
        "compact_exact": compact["exact"], "delivery": delivery(),
    }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
