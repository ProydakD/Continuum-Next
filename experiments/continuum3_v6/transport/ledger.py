"""Автономный журнал. Единственный транспорт — запись в локальный SQLite."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from . import digest, encode, sha256
from .queue import lines, utc


def scope(row: dict, queue_sha256: str) -> dict:
    return {
        "owner": row["owner"], "series": row["series"], "role": row["role"],
        "provider": row["profile"]["provider"], "model": row["profile"]["model"],
        "profile_sha256": digest(row["profile"]), "registration": row["registration"],
        "queue_sha256": queue_sha256,
    }


def binding(row: dict, attempt: str) -> dict:
    return {k: row[k] for k in ("assignment_id", "role", "schema", "policy",
                                "packet_sha256", "snapshot_sha256", "variants_sha256",
                                "mapping_sha256")} | {
        "attempt": attempt, "model": row["profile"]["model"], "request_sha256": digest(row)
    }


def _valid(row: dict, attempt: str, receipt: dict) -> bool:
    bound = binding(row, attempt)
    if not isinstance(receipt, dict) or set(receipt) != set(bound) | {
            "response_id", "body", "body_sha256"}:
        return False
    return (all(receipt[k] == v for k, v in bound.items())
            and all(isinstance(receipt[k], str) and receipt[k].strip()
                    for k in ("response_id", "body"))
            and receipt["body_sha256"] == digest(receipt["body"]))


def _saved_receipt(job) -> dict | None:
    if not job or not job["receipt"] or not job["attempt"]:
        return None
    try:
        row, receipt = json.loads(job["payload"]), json.loads(job["receipt"])
        if (_valid(row, job["attempt"], receipt) and receipt["response_id"] == job["response_id"]
                and job["aid"] == row["assignment_id"]):
            return receipt
    except (ValueError, KeyError, TypeError):
        return None
    return None


def _event(db, aid: str | None, result: str, *, stop=False) -> str:
    if stop:
        db.execute("UPDATE control SET hold=? WHERE hold IS NULL", (result,))
    db.execute("INSERT INTO events VALUES(?,?,?,?)", (utc(), aid, result, _held(db)))
    return result


def _held(db) -> str | None:
    return db.execute("SELECT hold FROM control").fetchone()[0]


class Journal:
    """Межпроцессная сериализация. Нет HTTP, SDK, выдачи реального разрешения или retry."""

    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _transaction(self):
        uri = self.path.resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    @classmethod
    def create(cls, path: Path, rows: list[dict]):
        path.touch(exist_ok=False)
        journal = cls(path)
        # Настоящий кандидат всегда заблокирован, даже при полном совпадении scope.
        sandbox = rows and all(
            r["owner"] == "simulation" and r["profile"]["provider"] == "local-double"
            and r["registration"] == "simulation/1" and r["state"] == "fixture"
            for r in rows
        )
        with journal._transaction() as db:
            db.execute("CREATE TABLE control (queue_sha256 TEXT NOT NULL, hold TEXT)")
            db.execute("INSERT INTO control VALUES(?,?)",
                       (sha256(lines(rows)), None if sandbox else "owner_hold"))
            db.execute("""CREATE TABLE jobs (
                aid TEXT PRIMARY KEY, payload BLOB NOT NULL, state TEXT DEFAULT 'queued',
                attempt TEXT UNIQUE, response_id TEXT UNIQUE, receipt BLOB,
                score INTEGER, charge_id TEXT UNIQUE)""")
            db.execute("CREATE TABLE events (utc TEXT, aid TEXT, result TEXT, hold TEXT)")
            db.executemany("INSERT INTO jobs(aid,payload) VALUES(?,?)",
                           [(r["assignment_id"], encode(r)) for r in rows])
            _event(db, None, "fixture_created" if sandbox else "owner_hold")
        return journal

    def intent(self, aid: str) -> str:
        with self._transaction() as db:
            made = db.execute("UPDATE jobs SET state='intent' WHERE aid=? AND state='queued'", (aid,))
            return _event(db, aid, "intent" if made.rowcount else "not_queued")

    def pause(self) -> str:
        with self._transaction() as db:
            return _event(db, None, "paused", stop=True)

    def cancel(self, aid: str) -> str:
        with self._transaction() as db:
            done = db.execute("""UPDATE jobs SET state='cancelled'
                                 WHERE aid=? AND state IN ('queued','intent')""", (aid,))
            if done.rowcount:
                return _event(db, aid, "cancelled")
            return _event(db, aid, "cancel_after_start", stop=True)

    def start(self, row: dict, permit: dict | None = None) -> str:
        """Commit записи attempt и есть старт дублёра, а не разрешение на будущий вызов."""
        aid = row["assignment_id"]
        with self._transaction() as db:
            job = db.execute("SELECT * FROM jobs WHERE aid=?", (aid,)).fetchone()
            if not job or job["payload"] != encode(row):
                return _event(db, aid, "registration_mismatch", stop=True)
            if _held(db):
                return _event(db, aid, "held")
            queue = db.execute("SELECT queue_sha256 FROM control").fetchone()[0]
            jobs = list(db.execute("SELECT * FROM jobs ORDER BY rowid"))
            current = sha256(b"".join(j["payload"] + b"\n" for j in jobs))
            if queue != current:
                return _event(db, aid, "queue_mismatch", stop=True)
            started = [j["aid"] for j in jobs if j["attempt"]]
            recorded = [e["aid"] for e in db.execute("SELECT aid FROM events WHERE result='mock_started'")]
            if (sorted(started) != sorted(recorded)
                    or any(j["charge_id"] and not _saved_receipt(j) for j in jobs)):
                return _event(db, aid, "ledger_mismatch", stop=True)
            # Неопределённое списание блокирует даже следующий, отличный запрос.
            if any(j["attempt"] and not j["charge_id"] for j in jobs):
                return _event(db, aid, "reconciliation_required", stop=True)
            if job["state"] != "intent":
                return _event(db, aid, "not_intended")
            if row["profile"]["provider"] != "local-double" or permit != scope(row, queue):
                return _event(db, aid, "no_permit", stop=True)
            attempt = digest([queue, aid])
            db.execute("UPDATE jobs SET state='started',attempt=? WHERE aid=?", (attempt, aid))
            return _event(db, aid, "mock_started")

    def receive(self, aid: str, receipt: dict) -> str:
        with self._transaction() as db:
            job = db.execute("SELECT * FROM jobs WHERE aid=?", (aid,)).fetchone()
            if not job or not job["attempt"] or not _valid(
                    json.loads(job["payload"]), job["attempt"], receipt):
                return _event(db, aid, "invalid_receipt", stop=True)
            other = db.execute("SELECT 1 FROM jobs WHERE response_id=?",
                               (receipt["response_id"],)).fetchone()
            if job["receipt"] or other:
                return _event(db, aid, "duplicate_receipt", stop=True)
            state = "late" if _held(db) else "received"
            db.execute("UPDATE jobs SET state=?,response_id=?,receipt=? WHERE aid=?",
                       (state, receipt["response_id"], encode(receipt), aid))
            return _event(db, aid, state)

    def record_score(self, aid: str, response_id: str, success: bool) -> str:
        if type(success) is not bool:
            raise ValueError("score must be boolean")
        with self._transaction() as db:
            job = db.execute("SELECT * FROM jobs WHERE aid=?", (aid,)).fetchone()
            if not _saved_receipt(job) or response_id != job["response_id"] or job["score"] is not None:
                return _event(db, aid, "score_rejected", stop=True)
            db.execute("UPDATE jobs SET score=? WHERE aid=?", (success, aid))
            return _event(db, aid, "scored")

    def record_charge(self, aid: str, response_id: str, charge_id: str) -> str:
        with self._transaction() as db:
            if not isinstance(charge_id, str) or not charge_id.strip():
                return _event(db, aid, "charge_unknown", stop=True)
            job = db.execute("SELECT * FROM jobs WHERE aid=?", (aid,)).fetchone()
            if not _saved_receipt(job) or response_id != job["response_id"]:
                return _event(db, aid, "charge_rejected", stop=True)
            result = db.execute("""UPDATE OR IGNORE jobs SET charge_id=?
                                   WHERE aid=? AND charge_id IS NULL""", (charge_id, aid))
            if not result.rowcount:
                return _event(db, aid, "charge_rejected", stop=True)
            return _event(db, aid, "mock_charge")

    def replay(self, row: dict) -> dict | None:
        aid = row["assignment_id"]
        with self._transaction() as db:
            job = db.execute("SELECT * FROM jobs WHERE aid=?", (aid,)).fetchone()
            if not job or not job["receipt"]:
                _event(db, aid, "missing")
                return None
            receipt = _saved_receipt(job)
            if not receipt or job["payload"] != encode(row):
                _event(db, aid, "replay_mismatch", stop=True)
                return None
            _event(db, aid, "replayed")
            return receipt

    def backup(self, path: Path):
        """Копия годится только для сверки: не запускаем задачи из старого снимка."""
        path.touch(exist_ok=False)
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as src, closing(sqlite3.connect(path)) as copy:
            src.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("damaged backup")
        restored = Journal(path)
        with restored._transaction() as db:
            _event(db, None, "backup_hold", stop=True)
        return restored

    def report(self) -> dict:
        with self._transaction() as db:
            queue = db.execute("SELECT queue_sha256 FROM control").fetchone()[0]
            events = [dict(r) for r in db.execute("SELECT * FROM events ORDER BY rowid")]
            jobs = []
            for job in db.execute("SELECT * FROM jobs ORDER BY rowid"):
                jobs.append({k: job[k] for k in job.keys() if k not in ("payload", "receipt")} | {
                    "request_sha256": sha256(job["payload"]),
                    "receipt_sha256": sha256(job["receipt"]) if job["receipt"] else None,
                    "mock_receipt": _saved_receipt(job),
                    "unresolved": bool(job["attempt"] and not job["charge_id"]),
                })
            return {"hold": _held(db), "events": events, "jobs": jobs, "queue_sha256": queue,
                    "mock_starts": sum(j["attempt"] is not None for j in jobs)}


def reconcile(expected: set[str], parts: list[dict]) -> None:
    """Полное однократное покрытие и уникальные ID во всех частях, включая разные БД."""
    jobs = [job for part in parts for job in part["jobs"]]
    if {j["aid"] for j in jobs} != expected or len(jobs) != len(expected):
        raise ValueError("invalid partition")
    for field in ("attempt", "response_id", "charge_id"):
        ids = [job[field] for job in jobs if job[field] is not None]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate " + field)
    for job in jobs:
        receipt = job["mock_receipt"]
        if job["response_id"] or job["charge_id"] or job["score"] is not None:
            if (not receipt or job["receipt_sha256"] != digest(receipt)
                    or job["aid"] != receipt["assignment_id"] or not job["attempt"]
                    or job["attempt"] != receipt["attempt"]
                    or job["response_id"] != receipt["response_id"]):
                raise ValueError("unbound receipt")
