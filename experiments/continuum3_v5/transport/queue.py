"""SQLite: один журнал на замороженную серию, транзакции только без сети."""

import sqlite3
from collections import Counter
from hashlib import sha256
from pathlib import Path
from time import time

from . import audit_api_sol_v1 as lint
from .protocol import (advance, assignment_id, calibration, canonical, decode, digest, envelope,
                       environment, nonempty, require, validate, validate_contracts)
from .wire import utc

SCHEMA = """
CREATE TABLE IF NOT EXISTS series (
    id INTEGER PRIMARY KEY CHECK(id=1), meta BLOB NOT NULL, seal TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assignments (
    id TEXT PRIMARY KEY, request BLOB NOT NULL, request_hash TEXT NOT NULL,
    parent TEXT UNIQUE REFERENCES dispatch(id));
CREATE TABLE IF NOT EXISTS dispatch (
    id TEXT PRIMARY KEY, aid TEXT NOT NULL REFERENCES assignments(id), attempt INTEGER NOT NULL,
    role TEXT NOT NULL, body_hash TEXT NOT NULL, prepared TEXT NOT NULL, sent TEXT, wire_hash TEXT,
    finished TEXT, receipt BLOB, receipt_hash TEXT, UNIQUE(aid,attempt));
CREATE INDEX IF NOT EXISTS pending ON dispatch(role,attempt DESC) WHERE sent IS NULL;
CREATE TABLE IF NOT EXISTS confirmations (
    response TEXT PRIMARY KEY, dispatch TEXT UNIQUE NOT NULL REFERENCES dispatch(id));
CREATE TABLE IF NOT EXISTS gates (role TEXT PRIMARY KEY, details BLOB NOT NULL);
CREATE TRIGGER IF NOT EXISTS frozen_assignment BEFORE UPDATE ON assignments
    BEGIN SELECT RAISE(ABORT,'frozen assignment'); END;
CREATE TRIGGER IF NOT EXISTS keep_assignment BEFORE DELETE ON assignments
    BEGIN SELECT RAISE(ABORT,'frozen assignment'); END;
CREATE TRIGGER IF NOT EXISTS keep_dispatch BEFORE DELETE ON dispatch
    BEGIN SELECT RAISE(ABORT,'frozen dispatch'); END;
CREATE TRIGGER IF NOT EXISTS keep_receipt BEFORE UPDATE ON dispatch
    WHEN OLD.finished IS NOT NULL OR (OLD.sent IS NOT NULL AND NEW.sent IS NOT OLD.sent)
    BEGIN SELECT RAISE(ABORT,'frozen attempt'); END;
"""
HEADER = {"series", "stage", "builder", "contracts"}
SELECT = ("SELECT d.*,a.request,a.request_hash,a.parent FROM dispatch d "
          "JOIN assignments a ON d.aid=a.id ")


class PlanHash:
    """SHA-256 канонического JSON с assignments первым ключом, без материализации массива."""
    def __init__(self):
        self.hash = sha256(b'{"assignments":[')
        self.n = 0

    def add(self, raw):
        if self.n:
            self.hash.update(b",")
        self.hash.update(raw)
        self.n += 1

    def finish(self, meta):
        self.hash.update(b"]," + canonical({k: meta[k] for k in HEADER})[1:])
        return self.hash.hexdigest()


class Queue:
    def __init__(self, path, *, create=False):
        target = Path(path).resolve().as_uri() + ("?mode=rwc" if create else "?mode=rw")
        self.db = sqlite3.connect(target, uri=True)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        if create:
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        if create:
            self.db.executescript(SCHEMA)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    def prepare(self, plan, rows=None):
        lint.profile()
        if rows is None:
            rows = plan["assignments"]
            require(isinstance(rows, list), "expected assignments list")
            plan = {k: v for k, v in plan.items() if k != "assignments"}
        require(set(plan) == HEADER and all(nonempty(plan[k]) for k in ("series", "builder"))
                and plan["stage"] in ("calibration", "dev", "check", "final"), "invalid plan")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            exists = self.db.execute("SELECT id FROM series").fetchone()
            stamp = PlanHash()
            meta = dict(plan, environment=environment(), schema_version=2)
            for row in rows:
                if not stamp.n:
                    meta["study"] = row["study"]
                    validate_contracts(meta["study"], meta["contracts"])
                require(row["step"] == 0, "initial step must be zero")
                raw = canonical(row)
                stamp.add(raw)
                if not exists:
                    self._add(meta, row, raw, None)
            require(stamp.n, "empty plan")
            meta.update(n_initial=stamp.n, plan_sha256=stamp.finish(meta))
            if exists:
                require(self.metadata() == meta, "journal already frozen")
            else:
                self.db.execute("INSERT INTO series VALUES(1,?,?)", (canonical(meta), digest(meta)))

    def metadata(self):
        record = self.db.execute("SELECT * FROM series").fetchone()
        require(record and sha256(record["meta"]).hexdigest() == record["seal"],
                "missing or corrupt series")
        return decode(record["meta"])

    def checked_meta(self):
        meta = self.metadata()
        lint.profile()
        require(meta["environment"] == environment(), "transport drift: review before execution")
        return meta

    def _add(self, meta, row, raw, parent):
        aid = assignment_id(meta["series"], row)
        self.db.execute("INSERT INTO assignments VALUES(?,?,?,?)",
                        (aid, raw, sha256(raw).hexdigest(), parent))
        return self.attempt(meta, row, aid, 1)

    def attempt(self, meta, row, aid, attempt):
        dispatch = f"{aid}:step-{row['step']}:try-{attempt}"
        validate(row, meta, dispatch)
        self.db.execute(
            "INSERT INTO dispatch(id,aid,attempt,role,body_hash,prepared) VALUES(?,?,?,?,?,?)",
            (dispatch, aid, attempt, row["role"], digest(row["body"]), utc()))
        return dispatch

    def get(self, dispatch):
        item = self.db.execute(SELECT + "WHERE d.id=?", (dispatch,)).fetchone()
        require(item, "no such dispatch")
        return item

    def append(self, step):
        require(set(step) == {"parent", "phase", "outputs"}, "invalid step fields")
        meta = self.checked_meta()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            parent = self.get(step["parent"])
            require(parent["receipt"] and digest(decode(parent["receipt"])) == parent["receipt_hash"],
                    "missing or corrupt parent receipt")
            row = advance(meta, decode(parent["request"]), decode(parent["receipt"]),
                          step["phase"], step["outputs"])
            prior = self.db.execute("SELECT request FROM assignments WHERE parent=?",
                                    (parent["id"],)).fetchone()
            raw = canonical(row)
            if prior:
                require(prior["request"] == raw, "different step already frozen")
                return False
            self._add(meta, row, raw, parent["id"])
            return True

    def append_calibration(self):
        require(self.metadata()["plan_sha256"] == digest(calibration("VI")),
                "only VI calibration")
        added = 0
        for record in list(self.receipts()):
            result = record["result"]
            if (record["step"] == 0 and result and result["format_valid"] and result["calls"]):
                outputs = [dict(type="function_call_output", call_id=call["call_id"], output="blue")
                           for call in result["calls"]]
                added += self.append(dict(parent=record["dispatch_id"], phase="answer",
                                          outputs=outputs))
        return added

    def gates(self):
        return {r[0]: decode(r[1]) for r in self.db.execute("SELECT role,details FROM gates")}

    def save_gate(self, role, gate):
        self.db.execute("INSERT OR REPLACE INTO gates VALUES(?,?)", (role, canonical(gate)))

    def retry(self, dispatch):
        meta = self.checked_meta()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            item = self.get(dispatch)
            receipt = decode(item["receipt"]) if item["receipt"] else {}
            require(receipt.get("transport") == "rejected"
                    and receipt["http"] in (401, 403, 404, 429), "not an eligible rejection")
            gate = self.gates().get(item["role"], {})
            require(max(receipt["retry_at"] or 0, gate.get("resume_at", 0)) <= time(),
                    "respect provider Retry-After")
            if gate.get("blocked_by") == dispatch:
                gate.pop("blocked_by")
                gate.pop("category")
                self.save_gate(item["role"], gate)
            return self.attempt(meta, decode(item["request"]), item["aid"], item["attempt"] + 1)

    def check_item(self, meta, item):
        row = decode(item["request"])
        require(item["aid"] == assignment_id(meta["series"], row)
                and item["request_hash"] == sha256(item["request"]).hexdigest()
                and row["role"] == item["role"], "assignment mismatch")
        require(item["id"] == f"{item['aid']}:step-{row['step']}:try-{item['attempt']}",
                "dispatch ID mismatch")
        validate(row, meta, item["id"])
        if item["parent"]:
            previous = self.get(item["parent"])
            result = decode(previous["receipt"])
            outputs = row["body"]["input"][-len(result["calls"]):]
            check = advance(meta, decode(previous["request"]), result, row["phase"], outputs)
            require(canonical(check) == canonical(row), "VI history drift")
        require(digest(row["body"]) == item["body_hash"]
                and (not item["sent"] or item["wire_hash"] == item["body_hash"]),
                "wire hash mismatch")
        if item["finished"]:
            require(item["receipt_hash"] == sha256(item["receipt"]).hexdigest(),
                    "receipt hash mismatch")
        return row

    def audit(self, export=None):
        meta = self.metadata()
        lint.profile()
        validate_contracts(meta["study"], meta["contracts"])
        groups = Counter()
        stamp = PlanHash()
        # Уникальность dispatch_id гарантирует PK; не держать set из миллионов строк.
        for item in self.db.execute(SELECT + "ORDER BY d.rowid"):
            row = self.check_item(meta, item)
            if not item["parent"] and item["attempt"] == 1:
                stamp.add(item["request"])
            groups[row["study"] + "/" + row["role"]] += 1
            if export:
                export.write(canonical(envelope(item["id"], row)) + b"\n")
        require(stamp.n == meta["n_initial"] and stamp.finish(meta) == meta["plan_sha256"],
                "incomplete or reordered initial queue")
        return dict(ok=True, groups=dict(groups), records=sum(groups.values()),
                    plan_sha256=meta["plan_sha256"], series=meta["series"],
                    same_runtime=meta["environment"] == environment())

    def run(self, sender, workers=1):
        from .dispatch import run
        return run(self, self.checked_meta(), sender, workers)

    def receipts(self):
        for item in self.db.execute(
                "SELECT d.*, a.request,a.parent FROM dispatch d JOIN assignments a ON d.aid=a.id "
                "ORDER BY d.rowid"):
            row = decode(item["request"])
            body = row.pop("body")
            state = "terminal" if item["finished"] else "sending" if item["sent"] else "prepared"
            yield dict(row, requested_model=body["model"], dispatch_id=item["id"],
                       assignment_id=item["aid"], attempt=item["attempt"], parent=item["parent"],
                       body_sha256=item["body_hash"], wire_sha256=item["wire_hash"],
                       prepared=item["prepared"], sent=item["sent"], finished=item["finished"],
                       state=state, result=decode(item["receipt"]) if item["receipt"] else None)

    def status(self):
        meta = self.metadata()
        counts = Counter()
        reasons = Counter()
        uncertain = Counter()
        for item in self.db.execute("SELECT role,sent,finished,receipt FROM dispatch"):
            state = "terminal" if item["finished"] else "sending" if item["sent"] else "prepared"
            counts[item["role"] + "/" + state] += 1
            if state == "sending":
                uncertain[item["role"]] += 1
            if item["receipt"]:
                receipt = decode(item["receipt"])
                if receipt["transport"] == "unknown":
                    uncertain[item["role"]] += 1
                reasons[item["role"] + "/" + str(receipt["reason"] or receipt["status"])] += 1
        n = self.db.execute("SELECT COUNT(*) FROM confirmations").fetchone()[0]
        return dict(series=meta["series"], stage=meta["stage"], initial=meta["n_initial"],
                    plan_sha256=meta["plan_sha256"], states=dict(counts), reasons=dict(reasons),
                    unique_receipts=n, unresolved=dict(uncertain), gates=self.gates())
