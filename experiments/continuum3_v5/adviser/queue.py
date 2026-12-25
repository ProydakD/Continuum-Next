"""Независимый локальный outbox. Рабочий процесс с сетью запускается только после фиксации плана."""

import re
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from .protocol import MODELS, PATHS, canonical, decode, digest, parse, require


def utc():
    return datetime.now(timezone.utc).isoformat()


def retry_after(value):
    from email.utils import parsedate_to_datetime
    if not value:
        return None
    try:
        if value.isdecimal():
            return time.time() + int(value)
        return parsedate_to_datetime(value).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def price(provider, usage, tier, day):
    """Расчётная цена только Standard, обычный короткий контекст, запись кэша 30 мин."""
    if day != "2026-12-25" or tier not in ("default", "standard") or not isinstance(usage, dict):
        return None
    n, out = usage.get("input_tokens"), usage.get("output_tokens")
    cache = usage.get("input_tokens_details")
    if type(cache) is not dict:
        return None
    read, write = cache.get("cached_tokens"), cache.get("cache_write_tokens")
    if (any(type(x) is not int or x < 0 for x in (n, out, read, write))
            or read + write > n or n > 272000):
        return None
    rates = (0.10, 0.01, 0.125, 0) if provider == "decisions" else (8, .40, 10, 40)
    return sum(a * b for a, b in zip((n - read - write, read, write, out), rates, strict=True)) / 1e6


def _identifier(value):
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:-]+", value):
        return value
    return None


def project(ticket, code, headers, raw):
    """Сетевой ответ не является командой или фактом. Храним только доступную проекцию."""
    provider = ticket["provider"]
    result = dict(transport="http", http=code, status="unknown", format_valid=False, item=None,
                  request_id=_identifier(headers.get("x-request-id")), response_id=None,
                  retry_after=retry_after(headers.get("retry-after")), reason=f"http_{code}",
                  model=None, usage=None, estimated_usd=None)
    try:
        wire = parse(raw)
        require(type(wire) is dict)
        if code != 200:
            error = wire.get("error")
            if type(error) is dict:
                result["error_code"] = _identifier(error.get("code")) or _identifier(error.get("type"))
            return result
        result.update(status=_identifier(wire.get("status")) or ("completed" if provider == "decisions"
                                                                else "unknown"),
                      model=_identifier(wire.get("model")), response_id=_identifier(wire.get("id")))
        usage = wire.get("usage")
        if type(usage) is dict:
            # Не копировать произвольные объекты из ответа провайдера.
            clean = {k: usage[k] for k in ("input_tokens", "output_tokens", "total_tokens")
                     if type(usage.get(k)) is int}
            for kind, allowed in (("input", ("cached_tokens", "cache_write_tokens")),
                                  ("output", ("reasoning_tokens",))):
                name = kind + "_tokens_details"
                details = usage.get(name)
                if type(details) is dict:
                    clean[name] = {k: details[k] for k in allowed if type(details.get(k)) is int}
            tier = _identifier(wire.get("service_tier")) or ("standard" if provider == "decisions" else None)
            result.update(usage=clean, tier=tier, estimated_usd=price(provider, clean, tier, utc()[:10]))
        if not re.fullmatch(re.escape(MODELS[provider]) + r"(?:-\d{4}-\d{2}-\d{2})?", result["model"] or ""):
            result["reason"] = "profile_mismatch"
            return result
        if result["status"] != "completed":
            result["reason"] = "incomplete"
            return result
        item = decode(ticket, wire)
        result.update(item=item, reason="ok", format_valid=True)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, IndexError) as exc:
        if code == 200:
            result["reason"] = "refusal" if str(exc) == "refusal" else "invalid_format"
    return result


def open_sender(provider):
    """Единственный сетевой путь: прямой POST без SDK, редиректов и неявных повторов."""
    import os
    from http.client import HTTPSConnection

    secret = os.environ.get("OPENAI_API_KEY")
    require(secret, "no_configured_access")

    def send(payload):
        conn = HTTPSConnection("api.openai.com")
        try:
            conn.request("POST", PATHS[provider], body=payload,
                         headers={"Authorization": "Bearer " + secret, "Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
        finally:
            conn.close()

    return send


class Queue:
    def __init__(self, path, *, create=False, write=False):
        if create:
            Path(path).touch(exist_ok=False)
        mode = "rw" if create or write else "ro"
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=" + mode, uri=True)
        self.db.row_factory = sqlite3.Row
        if create:
            self.db.executescript("""
                CREATE TABLE manifest(meta TEXT NOT NULL, plan TEXT NOT NULL);
                CREATE TABLE plans(
                    assignment TEXT PRIMARY KEY, label TEXT NOT NULL,
                    ticket_hash TEXT UNIQUE NOT NULL, ticket TEXT NOT NULL);
                CREATE TABLE dispatch(
                    id TEXT PRIMARY KEY, assignment TEXT NOT NULL REFERENCES plans(assignment),
                    attempt INTEGER NOT NULL, state TEXT NOT NULL, prepared TEXT NOT NULL,
                    sent TEXT, finished TEXT, result TEXT, UNIQUE(assignment,attempt));
                CREATE INDEX ready ON dispatch(state);
            """)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    def _insert(self, assignment, attempt):
        self.db.execute("INSERT INTO dispatch(id,assignment,attempt,state,prepared) VALUES(?,?,?,'prepared',?)",
                        (assignment + ":" + str(attempt), assignment, attempt, utc()))

    def prepare(self, meta, entries):
        require(not self.db.execute("SELECT 1 FROM manifest").fetchone(), "frozen")
        meta = dict(meta, python=sys.version.split()[0], transport="stdlib_https_v1",
                    provider_model=MODELS[meta["provider"]])
        hashes = []
        with self.db:
            for label, ticket in entries:
                require(ticket["provider"] == meta["provider"])
                key, stamp = digest(label), digest(ticket)
                self.db.execute("INSERT INTO plans VALUES(?,?,?,?)", (key, canonical(label), stamp,
                                                                     canonical(ticket)))
                self._insert(key, 0)
                hashes.append([key, stamp])
            require(hashes, "empty_series")
            plan = digest([meta, hashes])
            self.db.execute("INSERT INTO manifest VALUES(?,?)", (canonical(meta), plan))
        return self.audit()

    def audit(self):
        manifest, = self.db.execute("SELECT * FROM manifest")
        meta = parse(manifest["meta"])
        hashes = []
        for record in self.db.execute("SELECT * FROM plans ORDER BY rowid"):
            ticket = parse(record["ticket"])
            label = parse(record["label"])
            require(digest(ticket) == record["ticket_hash"] and digest(label) == record["assignment"]
                    and digest(ticket["body"]) == ticket["body_sha256"]
                    and ticket["provider"] == meta["provider"]
                    and ticket["body"]["model"] == MODELS[meta["provider"]], "changed_request")
            hashes.append([record["assignment"], record["ticket_hash"]])
        require(digest([meta, hashes]) == manifest["plan"], "changed_plan")
        counts = self.db.execute("""
            SELECT count(DISTINCT p.assignment), count(d.id), count(DISTINCT d.id)
            FROM plans p JOIN dispatch d USING(assignment)
        """).fetchone()
        require(counts[0] == len(hashes) and counts[1] == counts[2] ==
                self.db.execute("SELECT count(*) FROM dispatch").fetchone()[0], "incomplete_ledger")
        return dict(meta=meta, plan_sha256=manifest["plan"], assignments=len(hashes), attempts=counts[1])

    def retry(self, dispatch):
        # Только отдельно подтверждённая попытка после явного отказа до выполнения.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT * FROM dispatch WHERE id=? AND state='terminal'", (dispatch,)).fetchone()
            require(row is not None, "not_terminal")
            result = parse(row["result"])
            require(result.get("http") in (401, 403, 429) and not result.get("response_id")
                    and time.time() >= (result.get("retry_after") or 0), "retry_not_allowed")
            self._insert(row["assignment"], row["attempt"] + 1)

    def drain(self, provider, plan_hash, send):
        audited = self.audit()
        require(audited["plan_sha256"] == plan_hash and audited["meta"]["provider"] == provider, "plan_mismatch")
        for saved, in self.db.execute("SELECT result FROM dispatch WHERE state='terminal'"):
            result = parse(saved)
            require(time.time() >= (result.get("retry_after") or 0), "provider_retry_after")
        ids = [r[0] for r in self.db.execute("SELECT id FROM dispatch WHERE state='prepared' ORDER BY rowid")]
        for dispatch in ids:
            with self.db:
                changed = self.db.execute("UPDATE dispatch SET state='sending', sent=? WHERE id=? AND state='prepared'",
                                          (utc(), dispatch)).rowcount
                if not changed:
                    continue
                row = self.db.execute("SELECT ticket,ticket_hash FROM plans JOIN dispatch USING(assignment) "
                                      "WHERE id=?", (dispatch,)).fetchone()
                ticket = parse(row["ticket"])
                require(digest(ticket) == row["ticket_hash"] and ticket["provider"] == provider)
                payload = canonical(ticket["body"]).encode()
            # К этому моменту sending сохранён, повтор после неизвестного списания невозможен.
            start = time.perf_counter()
            try:
                code, headers, raw = send(payload)
            except Exception:
                elapsed = time.perf_counter() - start
                result = dict(transport="unknown", format_valid=False, reason="delivery_unknown",
                              status="unknown", item=None, estimated_usd=None)
            else:
                elapsed = time.perf_counter() - start
                result = project(ticket, code, headers, raw)
            result.update(network_ms=elapsed * 1000, ticket_sha256=row["ticket_hash"],
                          dispatch_id=dispatch)
            with self.db:
                self.db.execute("UPDATE dispatch SET state='terminal', finished=?, result=? WHERE id=?",
                                (utc(), canonical(result), dispatch))
            if (result.get("http") in (401, 403, 404, 429) or result.get("reason") == "profile_mismatch"
                    or (result.get("retry_after") or 0) > time.time()):
                break

    def receipt(self, ticket_hash):
        row = self.db.execute("""
            SELECT result FROM plans JOIN dispatch USING(assignment)
            WHERE ticket_hash=? ORDER BY attempt DESC LIMIT 1
        """, (ticket_hash,)).fetchone()
        return parse(row[0]) if row and row[0] is not None else None

    def recount(self):
        out = self.audit()
        reasons, states, models, tokens, timings = Counter(), Counter(), Counter(), Counter(), []
        completion = Counter()
        costs, unknown, valid, ids = [], 0, 0, set()
        for row in self.db.execute("SELECT * FROM dispatch"):
            states[row["state"]] += 1
            if row["state"] == "prepared":
                continue
            if row["state"] == "sending":
                unknown += 1
                continue
            result = parse(row["result"])
            completion[result["status"]] += 1
            reasons[result["reason"]] += 1
            models[result.get("model")] += 1
            valid += result["format_valid"]
            timings.append(result["network_ms"])
            for key, n in (result.get("usage") or {}).items():
                if type(n) is int:
                    tokens[key] += n
            if result.get("response_id") or result.get("request_id"):
                ids.add(result.get("response_id") or result["request_id"])
            if result["estimated_usd"] is None:
                unknown += 1
            else:
                costs.append(result["estimated_usd"])
        timings.sort()
        return dict(out, states=states, reasons=reasons, format_valid=valid, usage=tokens,
                    completion=completion, observed_ms=sum(timings),
                    models={k or "unknown": n for k, n in models.items()}, unique_provider_ids=len(ids),
                    median_ms=median(timings) if timings else None,
                    p95_ms=timings[(95 * len(timings) - 1) // 100] if timings else None,
                    estimated_usd=None if unknown else sum(costs), unknown_costs=unknown,
                    estimated_known_usd=sum(costs), started=len(timings) + states["sending"])
