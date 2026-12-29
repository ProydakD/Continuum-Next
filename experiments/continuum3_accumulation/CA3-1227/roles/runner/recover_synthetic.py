"""SYNTHETIC ONLY. Проверка 25 жёстких остановок и одной неоднозначной выдачи без модели."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from itertools import groupby
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from ledger import COUNTERS, EMPTY_BYTES, INPUTS, K, STATES, Ledger

LAB = Path(__file__).resolve().parents[2]
EXIT_AFTER_COMMIT = 73
STOPS = [(t, 1, state) for t in K for state in STATES] + [(200, 8, "issued")]


def require(condition, error):
    if not condition:
        raise RuntimeError(error)


def inputs(p, row):
    return {k: row[k] for k in (*INPUTS, "model", "effort", "started_ms", "session")} | {
        "assignment": p["id"], "synthetic": True,
    }


def stop(ledger, p, state):
    require(ledger.state(p["id"]) == state, "unexpected crash boundary")
    event = dict(step=p["step"], slot=p["slot"], wave=p["wave"], position=p["position"],
                 state=state, id=p["id"], **ledger.anchor())
    print(json.dumps(event), flush=True)
    # Намеренно обходим закрытие БД, finally и обработчики завершения Python.
    os._exit(EXIT_AFTER_COMMIT)


def run_segment(db, kit, index, prior):
    sys.path.insert(0, str(kit / "scripts"))
    import analyze
    import simulate
    import study

    d, _, plan, generated = simulate.generate(1)
    planned = {p["id"]: p for p in plan}
    rows = {r["id"]: r for r in generated}
    target = STOPS[index] if index < len(STOPS) else None

    def snapshot(parent):
        if not parent:
            return EMPTY_BYTES, EMPTY_BYTES
        logical = study.norm(["memory", parent, rows[parent]["before"]]).encode()
        profile = study.norm(["SYNTHETIC closed profile + index", parent, rows[parent]["after"]]).encode()
        return logical, profile

    with Ledger(db, plan, "synthetic", anchor=prior, resume=index > 0) as ledger:
        if prior:
            rid = prior["id"]
            require(ledger.state(rid) == prior["state"] and
                    all(ledger.anchor()[k] == prior[k] for k in ("head", "events")), "restart mismatch")
            if prior["state"] != "planned":
                try:
                    ledger.issue(rid, inputs(planned[rid], rows[rid]), *snapshot(planned[rid]["parent"]))
                except ValueError as error:
                    require("forbidden transition" in str(error), "wrong reissue rejection")
                else:
                    raise RuntimeError("paid id reissued")

        for _, wave in groupby(plan, key=lambda p: p["wave"]):
            batch = list(wave)
            for p in batch:
                rid = p["id"]
                if ledger.state(rid) == "planned":
                    if target == (p["step"], p["slot"], "planned") and p["position"] == 1:
                        stop(ledger, p, "planned")
                    ledger.issue(rid, inputs(p, rows[rid]), *snapshot(p["parent"]))
                    if target == (p["step"], p["slot"], "issued") and p["position"] == 1:
                        stop(ledger, p, "issued")
            # Не требуем одинакового порядка выдачи и готовности ответов.
            for p in reversed(batch):
                rid = p["id"]
                row = rows[rid]
                if ledger.state(rid) == "sealed":
                    continue
                if (p["step"], p["slot"], p["position"]) == (200, 8, 1):
                    ledger.lose(rid, row["ended_ms"], "SYNTHETIC: receipt missing after abrupt exit")
                    continue
                checkpoint = (p["step"], p["slot"])
                if ledger.state(rid) == "issued":
                    origin = p["parent"] if p["slot"] or p["arm"] == "A" else rid
                    # Вымышленные первичные квитанции доступны заранее только техническому тесту.
                    ledger.save(rid, {"assignment": rid, "synthetic": True, "stub": rid[:16]}, *snapshot(origin))
                    if target == (*checkpoint, "response_saved") and p["position"] == 1:
                        stop(ledger, p, "response_saved")
                if ledger.state(rid) == "response_saved":
                    ledger.judge(rid, {k: row[k] for k in ("status", "success", "critical")})
                    if target == (*checkpoint, "judged") and p["position"] == 1:
                        stop(ledger, p, "judged")
                if ledger.state(rid) == "judged":
                    ledger.seal(rid, {k: row[k] for k in ("ended_ms", "missing_reason", "confirmed", *COUNTERS)})
                    if target == (*checkpoint, "sealed") and p["position"] == 1:
                        stop(ledger, p, "sealed")

        require(target is None, "missed crash stop")
        summary = ledger.verify()
        require(not ledger.pending() and summary["lost"] == 1 and summary["events"] == 5400, "unfinished run")
        results = ledger.results()
        ledger.verify_results(results)
        validated = sum(1 for _ in analyze.validate(d, plan, results))
        require(validated == 1080, "kit validator count")
        for p, r, expected in zip(plan, results, generated, strict=True):
            require(study.digest(ledger.primary(r["id"])) == r["receipt"], "primary digest")
            require((r["before"], r["after"]) == (expected["before"], expected["after"]), "snapshot mismatch")
            if (p["step"], p["slot"], p["position"]) == (200, 8, 1):
                require(r["status"] == "lost" and all(r[k] is None for k in COUNTERS), "lost receipt")
            else:
                require(all(r[k] == expected[k] for k in expected if k != "receipt"), "changed row")
        by_checkpoint = {}
        for t in K:
            probes = [p for p in plan if p["step"] == t and p["role"] == "probe"]
            rebuild = [p for p in plan if t - 9 <= p["step"] <= t and p["role"] == "rebuild"]
            require(len(probes) == 48 and len(rebuild) == (0 if t == 10 else 10), "checkpoint size")
            for p in probes:
                record = ledger.record(p["id"])
                require(record["physical_before"] == record["physical_after"], "mutated profile")
                if p["arm"] == "D0":
                    require(record["before"] == study.EMPTY == record["physical_before"], "D0 not empty")
                if p["arm"] == "D10":
                    expected_parent = "D" if t == 10 else "D10"
                    parent = planned[p["parent"]]
                    require(parent["arm"] == expected_parent and parent["step"] == t, "D10 source")
                    require(ledger.record(parent["id"])["physical_after"] == record["physical_before"],
                            "D10 physical clone")
            by_checkpoint[t] = dict(probes=len(probes), rebuild=len(rebuild), probes_immutable=True,
                                    d10_source="D" if t == 10 else "D10", d0_empty=True)
        print(json.dumps(dict(**summary, checkpoints=by_checkpoint, kit_validated=validated,
                              primary_receipts_checked=len(results), rows_sha256=sha256(study.emit(results)).hexdigest())))


def run_all(base, kit):
    started = datetime.now(timezone.utc).isoformat()
    start = time.perf_counter()
    evidence = []
    for index in range(len(STOPS) + 1):
        command = [sys.executable, "-B", str(Path(__file__).resolve()), "--segment", str(index),
                   "--kit", str(kit), "--work", str(base), "--prior", json.dumps(evidence[-1] if evidence else None)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        expected = 0 if index == len(STOPS) else EXIT_AFTER_COMMIT
        require(result.returncode == expected, f"segment {index}: {result.returncode} {result.stderr}")
        receipt = json.loads(result.stdout)
        if expected:
            require((receipt["step"], receipt["slot"], receipt["state"]) == STOPS[index], "wrong stop")
            evidence.append(dict(receipt, exit_code=result.returncode))
    return dict(label="SYNTHETIC ONLY / no workers, model, memory adapters or judge",
                python=sys.version.split()[0], started_utc=started, elapsed_s=round(time.perf_counter() - start, 3),
                ledger_sha256=sha256(Path(__file__).with_name("ledger.py").read_bytes()).hexdigest(),
                test_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), restarts=len(evidence),
                duplicate_issues_rejected=sum(e["state"] != "planned" for e in evidence),
                crash_boundaries=evidence, summary=receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, default=LAB / "kit")
    parser.add_argument("--work", type=Path, default=LAB / "work" / "runner")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--segment", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--prior", type=json.loads, help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.work.mkdir(exist_ok=True, parents=True)
    if args.segment is not None:
        run_segment(args.work / "synthetic.sqlite", args.kit, args.segment, args.prior)
        return
    with tempfile.TemporaryDirectory(dir=args.work, prefix="synthetic-") as directory:
        report = run_all(Path(directory), args.kit)
    if args.report:
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: v for k, v in report.items() if k != "crash_boundaries"}, sort_keys=True))


if __name__ == "__main__":
    main()
