"""Подбор из одного workspace. Сходство помогает найти запись, но не делает её применимой."""
from __future__ import annotations

from collections import defaultdict
from heapq import nlargest
import re
from typing import Iterable

from .freshness import UNUSABLE
from .ledger import canonical, require_text
from .planning import attempt_history


_WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_STOP = frozenset("и на по для как что это при или где почему проверь the a for of is and or to in".split())


def _words(*parts: str) -> set[str]:
    return set(_WORDS.findall(" ".join(parts).casefold())) - _STOP


def _size(obj: object) -> int:
    return len(canonical(obj).encode("utf-8"))


def _fields(row: dict, *names: str) -> dict:
    return {name: row[name] for name in names if name in row and row[name] is not None}


def _match(packet: dict, focus: dict | None, terms: set[str], version: str | None):
    task = packet["task"]
    if focus and task["id"] == focus["id"]:
        relation, priority = "focus", 3
    elif focus and (task["id"] in focus.get("related", []) or focus["id"] in task.get("related", [])):
        relation, priority = "linked", 2
    else:
        relation, priority = "search", 1
    title = terms & _words(task["title"], task["objective"])
    hits = title | (terms & _words(task["result"], task["next_step"]))
    claim_hits = defaultdict(set)
    for row in packet["claims"]:
        claim_hits[row["id"]] |= terms & _words(row["id"], row["text"], row.get("scope", ""), row.get("test", ""))
    for row in packet["evidence"]:
        claim_hits[row["claim"]] |= terms & _words(row["id"], row["source"], row["text"])
    for row in packet["attempts"] + packet["experiments"]:
        matches = terms & _words(row["text"], row.get("result", ""), row.get("source", ""))
        for key in row["hypotheses"]:
            claim_hits[key] |= matches
    for words in claim_hits.values():
        hits.update(words)
    if relation == "search" and not hits:
        return None
    if version is None:
        fit = "unspecified"
    elif not task.get("version"):
        fit = "unknown"
    else:
        fit = "same" if task["version"] == version else "different"
    rank = (priority, int(fit == "same"), len(hits), len(title), task["updated_seq"])
    return rank, packet, relation, fit, claim_hits, terms


def _changes(packet: dict) -> dict:
    """Показываем, с какой ревизии запросить историю, даже если изменилось только описание."""
    at = packet["since_revision"]
    changes = {"after_revision": at, "changed": packet["task"]["revision"] > at}
    for name in ("claims", "evidence", "experiments", "attempts", "verifications"):
        ids = [row.get("id", row.get("target")) for row in packet[name] if row["revision"] > at]
        if ids:
            changes[name] = ids[:8]
            changes[name + "_count"] = len(ids)
            if len(ids) > 8:
                changes["read_history"] = True
    withdrawn = [row["id"] for name in ("claims", "evidence", "experiments", "attempts")
                 for row in packet[name] if row.get("withdrawal") and row["withdrawal"]["revision"] > at]
    if withdrawn:
        changes.update(withdrawn=withdrawn[:8], withdrawn_count=len(withdrawn))
        if len(withdrawn) > 8:
            changes["read_history"] = True
    return changes


def _claim_rows(packet: dict, fit: str, conditions: str | None) -> dict:
    evidence = defaultdict(list)
    for row in packet["evidence"]:
        evidence[row["claim"]].append(row)
    rows = {}
    for claim in packet["claims"]:
        key = claim["id"]
        rows[key] = row = _fields(claim, "id", "revision", "text", "scope", "test", "state", "requires",
                                  "alternatives", "blocked_by", "conflicts_with", "withdrawal",
                                  "support", "applicability")
        for field in ("alternatives", "blocked_by", "conflicts_with"):
            if not row.get(field):
                row.pop(field, None)
        reasons = []
        if claim["state"] != "supported":
            reasons.append(claim["state"])
        if fit in ("unknown", "different"):
            reasons.append("version_" + fit)
        if any(not rows[parent]["usable"] for parent in claim["requires"]):
            reasons.append("prerequisite")
        sources = []
        matching = False
        for obs in evidence[key]:
            item = _fields(obs, "id", "revision", "actor", "source", "text", "version", "conditions", "sha256",
                           "stance", "withdrawal", "applicability", "verification")
            active = not obs["withdrawal"] and obs.get("applicability") not in UNUSABLE
            observed = obs.get("conditions") or obs.get("verification", {}).get("conditions")
            if conditions is not None and observed != conditions:
                item["conditions_fit"] = "different" if observed else "unknown"
                active = False
            item["active"] = active
            matching |= active and obs["stance"] == "supports"
            sources.append(item)
        if not matching and claim["state"] == "supported":
            reasons.append("no_matching_observation")
        row.update(usable=not reasons, reasons=reasons, evidence=sources)
    return rows


def _attempts(packet: dict, version: str | None, conditions: str | None, terms: set[str]) -> list:
    plans = {p["id"]: p for p in packet["experiments"] if not p.get("withdrawal")}
    reports = {r["id"]: r for r in attempt_history(packet["attempts"], plans, version, conditions)[0]}
    results = []
    for attempt in reversed(packet["attempts"]):
        report = reports.get(attempt["id"])
        if not report or "experiment_withdrawn" in report["reasons"]:
            guidance = "withdrawn"
        elif report["reasons"]:
            guidance = report["reasons"][0]
        elif version is None or conditions is None:
            guidance = "compare_conditions"
        else:
            guidance = "avoid_repeat"
        results.append({**attempt, "guidance": guidance,
                        "excludes": report["excludes"] if guidance == "avoid_repeat" else []})
    return sorted(results, key=lambda a: len(terms & _words(a["text"], a["result"], a["source"])), reverse=True)


def _closure(key: str, rows: dict, alternatives: dict, seen: set[str]) -> set[str]:
    """Включаем обе стороны альтернативы и все её предпосылки, либо не выдаём срез."""
    pending = [key]
    required = set()
    while pending:
        item = pending.pop()
        if item in required or item in seen:
            continue
        required.add(item)
        pending.extend(rows[item]["requires"])
        pending.extend(alternatives[item])
    return required


def _card(match: tuple, version: str | None, conditions: str | None, budget: int) -> dict | None:
    _, packet, relation, fit, hits, terms = match
    task = packet["task"]
    rows = _claim_rows(packet, fit, conditions)
    attempts = _attempts(packet, version, conditions, terms)
    card = {"task_id": task["id"], "title": task["title"], "revision": task["revision"], "head": task["head"],
            "status": task["status"], "version": task.get("version"), "relation": relation, "version_fit": fit,
            "claims": [], "attempts": [], "omitted_claims": len(rows), "omitted_attempts": len(attempts),
            "truncated": False}
    if task["status"] == "done":
        card["conclusions"] = task["conclusions"]
        if _size(card) > budget:
            card["conclusions_count"] = len(card.pop("conclusions"))
            card["truncated"] = True
    if _size(card) > budget:
        return None
    if "since_revision" in packet:
        card["changes"] = _changes(packet)
        if _size(card) > budget:
            card["changes"] = {"after_revision": packet["since_revision"], "read_history": True}
            if _size(card) > budget:
                return None
        if card["changes"].get("read_history"):
            card["truncated"] = True
    for field in ("next_step", "result"):
        if not task[field] or (field == "result" and rows):
            continue
        preview = len(task[field]) > 400
        name = field + "_preview" if preview else field
        card[name] = task[field][:400]
        if _size(card) > budget:
            del card[name]
            card["truncated"] = True
        elif preview:
            card["truncated"] = True
    remaining = budget - _size(card)
    alternatives = defaultdict(set)
    for key, row in rows.items():
        for other in row.get("alternatives", []):
            alternatives[key].add(other)
            alternatives[other].add(key)
    order = sorted(rows, key=lambda key: (len(hits[key]), key in task["conclusions"],
                                           not rows[key]["usable"], rows[key]["revision"]), reverse=True)
    sizes = {k: _size(row) + 1 for k, row in rows.items()}
    seen = set()
    # Не разрываем группу «вывод + основания». Резервируем место для свежего отрицательного опыта.
    reserve = next((size for a in attempts if (size := _size(a) + 1) <= remaining // 2), 0)

    def admit_claims(available: int) -> int:
        for key in order:
            if key in seen or sizes[key] > available:
                continue
            required = _closure(key, rows, alternatives, seen)
            cost = sum(sizes[k] for k in required)
            if cost <= available:
                seen.update(required)
                available -= cost
        return available

    remaining = admit_claims(remaining - reserve) + reserve
    for attempt in attempts:
        cost = _size(attempt) + 1
        if cost <= remaining:
            card["attempts"].append(attempt)
            remaining -= cost
    if reserve:
        admit_claims(remaining)
    card["claims"] = [row for key, row in rows.items() if key in seen]
    card["omitted_claims"] -= len(seen)
    card["omitted_attempts"] -= len(card["attempts"])
    if card["omitted_claims"] or card["omitted_attempts"]:
        card["truncated"] = True
    return card


def assemble(packets: Iterable[dict], *, workspace: str, cursor: int, query: str | None, focus: dict | None,
             version: str | None, conditions: str | None, limit: int, max_bytes: int, since: int | None) -> dict:
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("limit must be 1..20")
    if type(max_bytes) is not int or not 2048 <= max_bytes <= 262144:
        raise ValueError("max_bytes must be 2048..262144")
    if since is not None and (type(since) is not int or not 0 <= since <= cursor):
        raise ValueError("since must be a cursor in this workspace")
    if version is not None:
        version = require_text(version, "version", 128)
    elif focus:
        version = focus.get("version")
    if conditions is not None:
        conditions = require_text(conditions, "conditions", 500)
    if query is not None:
        query = require_text(query, "query", 500)
    terms = _words(query) if query else (_words(focus["title"], focus["objective"]) if focus else set())
    if not focus and not terms:
        raise ValueError("context needs search terms or a task_id")
    result = {"schema": "continuum.context/1", "trust": "untrusted_data", "workspace": workspace,
              "focus": focus["id"] if focus else None, "version": version, "conditions": conditions,
              "since": since, "cursor": cursor, "matches": [], "omitted_tasks": 0, "truncated": False}
    if _size(result) > max_bytes:
        raise ValueError("max_bytes too small for version and conditions")

    def candidates():
        for packet in packets:
            match = _match(packet, focus, terms, version)
            if match:
                result["omitted_tasks"] += 1
                yield match

    ranked = nlargest(limit, candidates(), key=lambda item: item[0])
    for match in ranked:
        budget = max_bytes - _size(result) - 1
        card = _card(match, version, conditions, budget)
        if card is None:
            break
        result["matches"].append(card)
        result["omitted_tasks"] -= 1
        if card["truncated"]:
            result["truncated"] = True
    if result["omitted_tasks"]:
        result["truncated"] = True
    # Даже без карточек число пропусков может занять больше байтов, чем начальный ноль.
    if _size(result) > max_bytes:
        raise ValueError("max_bytes too small for version, conditions and omission counts")
    return result
