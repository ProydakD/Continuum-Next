"""Сверка точки остановки Transfer5. Не читает тела ответов и не меняет очередь."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from .audit import read, require, stream

ROLES = ("primary", "replication")


def check_queue(path, plan, counts):
    """Только метаданные знакомой БД. Несовпадение требует ручного разбора."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        (meta,), = db.execute("SELECT meta FROM series")
        require(json.loads(meta)["plan_sha256"] == plan, "different plan")
        gates = {r: json.loads(v).get("category") for r, v in db.execute("SELECT role, details FROM gates")}
        require(gates == dict.fromkeys(ROLES, "owner_hold"), "owner hold not confirmed")
        observed = {}
        for role, total, sent, done, mismatch in db.execute("""
            SELECT role, count(*), count(sent), count(finished),
                   sum((sent IS NULL) != (finished IS NULL))
              FROM dispatch GROUP BY role"""):
            require(not mismatch and sent == done, "unresolved delivery")
            observed[role] = (total, done)
        require(observed == counts, "queue changed")
        return db.execute("SELECT max(sent) FROM dispatch").fetchone()[0]


def verify(data, workspace=None):
    report = read(data / "runs/api/hold-audit.json")
    pause = datetime.fromisoformat(report["pause"])
    last = None
    completed_after = pending = finished = 0
    delivered = Counter()
    for row in stream(data / "runs/api/roster.jsonl.gz"):
        if row["sent"] is None:
            require(row["state"] == "prepared" and row["finished"] is None
                    and row["group"] == "check", "unexpected pending assignment")
            pending += 1
        else:
            start = datetime.fromisoformat(row["sent"])
            end = datetime.fromisoformat(row["finished"])
            require(start <= pause and row["state"] == "terminal" and start <= end,
                    "dispatch outside sealed activity")
            last = start if last is None else max(start, last)
            completed_after += int(end > pause)
            finished += 1
            if row["group"] == "check":
                delivered[row["role"]] += 1
    require(last == datetime.fromisoformat(report["last_sent"])
            and completed_after == report["previously_sent_finished_later"]
            and report["new_dispatches_after"] == 0, "different pause history")
    require(finished == read(data / "runs/api/accounting.json")["unique_receipts"], "delivery count")
    schedules = read(data / "assignments/locks/III-assignments.json")
    blocks = schedules["assignments"]
    require(len(blocks) == report["III_blocks"] and set(blocks) == {f"b{i:04d}" for i in range(len(blocks))}
            and len({b["plan_sha256"] for b in blocks.values()}) == len(blocks), "block plans")
    totals = Counter()
    if workspace is not None:
        hold = read(workspace / "network/OWNER-HOLD.json")
        require(hold["at"] == report["pause"], "different owner decision")
    for name, cfg in blocks.items():
        count = cfg["source"]["assignments"]
        require(count > 0 and count % len(ROLES) == 0, "unexpected block")
        each = count // len(ROLES)
        totals.update(dict.fromkeys(ROLES, each))
        if workspace is not None:
            db = workspace / "final/III/prepared" / name / "queue.sqlite"
            check_queue(db, cfg["plan_sha256"], dict.fromkeys(ROLES, (each, 0)))
    require(totals == report["III_pending"] and sum(totals.values()) == schedules["prepared"]
            and not schedules["sent"], "III totals")
    vi = read(data / "assignments/locks/VI-assignments.json")
    require(not vi["sent_at_lock"], "unexpected VI reports")
    for name in ("check", "vi-final"):
        cfg = report["controls"][name]
        require(cfg["gates"] == dict.fromkeys(ROLES, "owner_hold"), "missing control gate")
        expected = {}
        for role in ROLES:
            r = cfg["roles"][role]
            require(not r["in_flight"] and r["pending"] == r["total"] - r["terminal"]
                    and r["sent"] == r["terminal"] == (delivered[role] if name == "check" else 0),
                    "control dispatch counts")
            expected[role] = (r["total"], r["terminal"])
        require(sum(t - d for t, d in expected.values()) ==
                (pending if name == "check" else vi["assignments"]), "control count")
        if workspace is not None:
            most_recent = check_queue(workspace / "network" / name / "queue.sqlite",
                                      cfg["plan_sha256"], expected)
            require(most_recent == cfg["last_start"], "unexpected last request")
    return dict(pause=report["pause"], last_sent=report["last_sent"], completed=finished,
                completed_after=completed_after, III_check_pending=pending,
                III_final_pending=sum(totals.values()), VI_final_initial=vi["assignments"],
                local_queues_checked=0 if workspace is None else len(blocks) + 2)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("artifacts/continuum3-v5"))
    parser.add_argument("--workspace", type=Path, help="Дополнительно сверить локальные SQLite без записи")
    args = parser.parse_args()
    print(json.dumps(verify(args.data, args.workspace), indent=2))
