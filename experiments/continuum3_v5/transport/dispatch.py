"""Один координатор, необязательный пул HTTPS. Потоки не пишут в SQLite."""

from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from hashlib import sha256
from time import sleep, time

from . import pacing
from .accounting import price
from .protocol import MODELS, canonical, digest, require
from .wire import exchange, utc


def claim(queue, meta, active):
    """Проверить и зафиксировать ровно одну передачу до входа в сетевой код."""
    with queue.db:
        queue.db.execute("BEGIN IMMEDIATE")
        gates = queue.gates()
        now = time()
        waits, candidates = [], []
        for role in MODELS:
            candidate = queue.db.execute(
                "SELECT rowid,attempt,id FROM dispatch WHERE role=? AND sent IS NULL "
                "ORDER BY attempt DESC,rowid LIMIT 1", (role,)).fetchone()
            if candidate is None:
                continue
            allowed, until = pacing.eligibility(gates.get(role, {}), active[role], now)
            if allowed:
                candidates.append((-candidate["attempt"], candidate["rowid"], candidate["id"]))
            elif until:
                waits.append(until)
        if not candidates:
            return None, min(waits, default=None)
        dispatch = min(candidates)[2]
        item = queue.get(dispatch)
        row = queue.check_item(meta, item)
        payload = canonical(row["body"])
        sha = sha256(payload).hexdigest()
        sent = utc()
        changed = queue.db.execute(
            "UPDATE dispatch SET sent=?,wire_hash=? WHERE id=? AND body_hash=? AND sent IS NULL",
            (sent, sha, dispatch, sha)).rowcount
        require(changed == 1, "claim race")
        return (dispatch, row, payload, sent), None


def finish(queue, meta, job, result):
    dispatch, row, _, sent = job
    role = row["role"]
    with queue.db:
        queue.db.execute("BEGIN IMMEDIATE")
        if result["response_id"]:
            unique = queue.db.execute("INSERT OR IGNORE INTO confirmations VALUES(?,?)",
                                      (result["response_id"], dispatch)).rowcount
            if not unique:
                result.update(transport="duplicate", reason="duplicate_receipt", format_valid=False)
        gate, retry = pacing.update(queue.gates().get(role, {}), result, dispatch, time())
        queue.save_gate(role, gate)
        result["price"] = price(result, row["body"]["model"], sent[:10])
        queue.db.execute("UPDATE dispatch SET receipt=?,receipt_hash=?,finished=? WHERE id=?",
                         (canonical(result), digest(result), utc(), dispatch))
        if retry:
            item = queue.get(dispatch)
            queue.attempt(meta, row, item["aid"], item["attempt"] + 1)


def run(queue, meta, sender, workers):
    require(type(workers) is int and workers > 0, "positive pool capacity required")
    active = Counter()
    jobs = {}
    finished = Counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            until = None
            while len(jobs) < workers:
                job, until = claim(queue, meta, active)
                if job is None:
                    break
                dispatch, row, payload, _ = job
                jobs[pool.submit(exchange, sender, payload, dispatch, row)] = job
                active[row["role"]] += 1
            if not jobs and not until:
                break
            pause = max(0, until - time()) if until else None
            if not jobs:
                sleep(pause)
                continue
            # Время здесь только до следующего разрешения провайдера; HTTP не отменяется.
            done, _ = wait(jobs, timeout=pause, return_when=FIRST_COMPLETED)
            for future in done:
                job = jobs.pop(future)
                result = future.result()
                finish(queue, meta, job, result)
                role = job[1]["role"]
                active[role] -= 1
                finished[role + "/" + result["transport"]] += 1
    return dict(series=meta["series"], finished_now=dict(finished), gates=queue.gates())
