"""Открытые отказы локального дублёра: не модель, не оплаченные ответы."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from . import digest, encode, sha256
from .ledger import Journal, binding, reconcile, scope
from .queue import PROFILES, assignment, freeze, lines


def example(series: str, role: str) -> dict:
    variants = ["A", "B"]
    return {
        "series": series, "project": "toy", "case": "open", "arm": "control",
        "role": role, "repeat": 0, "round": 1, "schema": "toy-v1", "policy": "fixed-v1",
        "visible": {"label": "проба", "options": variants}, "variants": variants,
        "snapshot_sha256": digest({"revision": 1}), "mapping_sha256": digest({}),
    }


def fixture(case: str = "first") -> dict:
    row = assignment(dict(example("VI", "astra"), case=case), "simulation")
    row.update(profile={"provider": "local-double", "model": "stub"},
               owner="simulation", state="fixture", registration="simulation/1")
    row["assignment_id"] = digest([case, "fixture"])
    return row


def permit(rows: list[dict]) -> dict:
    return scope(rows[0], sha256(lines(rows)))


def receipt(journal: Journal, row: dict, response_id: str = "stub-response") -> dict:
    job = next(j for j in journal.report()["jobs"] if j["aid"] == row["assignment_id"])
    return binding(row, job["attempt"]) | {
        "response_id": response_id, "body": "A", "body_sha256": digest("A"),
    }


def _deny_socket(event, args):
    if event.startswith("socket."):
        raise RuntimeError("no sockets in offline exercise")


def crash(path: Path):
    sys.addaudithook(_deny_socket)
    rows = [fixture(), fixture("second")]
    job = Journal(path)
    if job.start(rows[0], permit(rows)) == "mock_started":
        os._exit(73)  # сразу после COMMIT, до квитанции и сверки
    raise RuntimeError("did not start mock")


def _scenarios(work: Path, held: dict) -> dict:
    journals, tests = {}, {}
    first, second = fixture(), fixture("second")
    aid = first["assignment_id"]
    grant = permit([first])

    def check(name, actual, expected):
        if actual != expected:
            raise RuntimeError(f"failed: {name}")
        tests[name] = actual

    def prepare(name, *rows):
        journal = Journal.create(work / (name + ".sqlite3"), list(rows))
        journals[name] = journal
        for row in rows:
            check(name + "/intent/" + row["case"], journal.intent(row["assignment_id"]), "intent")
        return journal

    owner = prepare("owner", held)
    check("owner/no_grant", owner.start(held), "held")
    check("owner/reopen_even_matching", Journal(owner.path).start(held, permit([held])), "held")
    check("owner/option", owner.start(dict(held, profile={"effort": "unsupported"})),
          "registration_mismatch")
    check("owner/starts", owner.report()["mock_starts"], 0)

    for field in [None, *grant]:
        name = f"denied_{field}"
        job = prepare(name, first)
        invalid = None if field is None else {**grant, field: "foreign"}
        check(name, job.start(first, invalid), "no_permit")
        check(name + "/resume", Journal(job.path).start(first, grant), "held")

    job = prepare("pre_pause", first)
    Journal(job.path).pause()
    check("pre_pause", job.start(first, grant), "held")
    job = prepare("cancellation", first)
    check("cancel", job.cancel(aid), "cancelled")
    check("cancel/restart", Journal(job.path).start(first, grant), "not_intended")
    check("missing", job.replay(first), None)

    job = prepare("two_workers", first)
    barrier = Barrier(2)

    def worker(_):
        barrier.wait(timeout=20)
        return Journal(job.path).start(first, grant)

    with ThreadPoolExecutor(2) as pool:
        check("workers", sorted(pool.map(worker, range(2))),
              ["mock_started", "reconciliation_required"])
    check("workers/starts", job.report()["mock_starts"], 1)

    rows = [first, second]
    job = prepare("crash", *rows)
    process = subprocess.run([
        sys.executable, "-B", "-X", "utf8", "-c",
        "import sys; from pathlib import Path; "
        "from experiments.continuum3_v6.transport.exercise import crash; "
        "crash(Path(sys.argv[1]))", str(job.path),
    ], capture_output=True, timeout=60, check=False)
    check("crash/exit", process.returncode, 73)
    check("crash/streams", [process.stdout.decode(), process.stderr.decode()], ["", ""])
    reopened = Journal(job.path)
    check("crash/no_other", reopened.start(second, permit(rows)), "reconciliation_required")
    check("crash/no_retry", reopened.start(first, permit(rows)), "held")
    check("crash/starts", reopened.report()["mock_starts"], 1)

    job = prepare("late", first)
    check("late/start", job.start(first, grant), "mock_started")
    job.pause()
    answer = receipt(job, first)
    check("late", job.receive(aid, answer), "late")
    check("late/duplicate", job.receive(aid, answer), "duplicate_receipt")
    check("late/no_auto_charge", job.report()["jobs"][0]["charge_id"], None)
    check("late/no_auto_score", job.report()["jobs"][0]["score"], None)
    response_id = answer["response_id"]
    check("late/score", job.record_score(aid, response_id, False), "scored")
    check("late/charge", job.record_charge(aid, response_id, "mock-only"), "mock_charge")
    check("late/double_charge", job.record_charge(aid, response_id, "twice"), "charge_rejected")
    restored = journals["copy"] = job.backup(work / "copy.sqlite3")
    check("copy/replay", restored.replay(first) == answer, True)
    check("copy/starts", restored.start(first, grant), "held")
    check("copy/changed", restored.replay(dict(first, snapshot_sha256=digest(2))), None)

    for field in ["body", "body_sha256", "attempt", "assignment_id", "model", "packet_sha256"]:
        name = "wrong_" + field
        job = prepare(name, first)
        check(name + "/start", job.start(first, grant), "mock_started")
        bad = receipt(job, first)
        bad[field] = "" if field == "body" else "foreign"
        check(name, job.receive(aid, bad), "invalid_receipt")
        check(name + "/no_retry", Journal(job.path).start(first, grant), "held")

    job = prepare("unknown_charge", first)
    check("unknown/start", job.start(first, grant), "mock_started")
    check("unknown/received", job.receive(aid, answer), "received")
    check("unknown/charge", job.record_charge(aid, response_id, ""), "charge_unknown")
    check("unknown/no_retry", Journal(job.path).start(first, grant), "held")
    check("unknown/starts", job.report()["mock_starts"], 1)

    job = prepare("other_shard", second)
    check("other/start", job.start(second, permit([second])), "mock_started")
    bid = second["assignment_id"]
    check("other/receipt", job.receive(bid, receipt(job, second)), "received")
    check("other/charge", job.record_charge(bid, response_id, "mock-other"), "mock_charge")
    parts = [journals["late"].report(), job.report()]
    for name, invalid, error in [
        ("gap", parts[:1], "invalid partition"),
        ("overlap", parts + parts, "invalid partition"),
        ("paid_twice", parts, "duplicate response_id"),
    ]:
        try:
            reconcile({aid, bid}, invalid)
        except ValueError as exc:
            check("merge/" + name, str(exc), error)
        else:
            raise RuntimeError("accepted " + name)

    reports = {name: j.report() for name, j in journals.items()}
    check("after_hold", sum(e["hold"] is not None and e["result"] == "mock_started"
                            for report in reports.values() for e in report["events"]), 0)
    return {"tests": tests, "reports": reports}


def exercise(out: Path) -> dict:
    sys.addaudithook(_deny_socket)
    out.mkdir(parents=True, exist_ok=False)
    source = out / "queue-input.jsonl"
    source.write_bytes(lines([example(*key) for key in PROFILES]))
    summary = freeze(out / "frozen", [source])
    held = assignment(example("IV", "primary"), "simulation")
    with TemporaryDirectory(dir=out) as work:
        report = _scenarios(Path(work), held)
    (out / "checks.json").write_bytes(encode(report["tests"]) + b"\n")
    (out / "journals.json").write_bytes(encode(report["reports"]) + b"\n")
    return summary | {"checks": len(report["tests"]), "external_requests": 0,
                      "scope": "simulation_only"}
