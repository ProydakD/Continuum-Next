"""Подбор из одного workspace. Сходство помогает найти запись, но не делает её применимой."""
from __future__ import annotations

from collections import defaultdict
from functools import cache
from hashlib import sha256
from heapq import nlargest
from pathlib import Path
import re
from typing import Callable, Iterable

from .compact import compact_context
from .applicability import evaluate, measured_sources, observation_target, project_version
from .ledger import canonical, require_text
from .planning import attempt_history
from .search import Query, attempt_keys, document, path_evidence

Shortlist = Callable[[Query, str | None, str | None, str | None], tuple[Iterable[dict], int, dict | None]]
SnapshotKey = str | Callable[[], str]


def _size(obj: object) -> int:
    return len(canonical(obj).encode("utf-8"))


_PAGE_PLACEHOLDER = "0" * 32 + "." + "0" * 64
PAGE_OVERHEAD = _size({"next_page": _PAGE_PLACEHOLDER}) - 1  # поле с запятой, без скобок


def check_evidence_mode(mode: str, *, for_use: bool) -> None:
    if not isinstance(mode, str) or mode not in ("full", "refs"):
        raise ValueError("evidence_mode must be full or refs")
    if mode == "refs" and for_use is not True:
        raise ValueError("evidence_mode=refs requires for_use=true (--for-use)")


def _fields(row: dict, *names: str) -> dict:
    return {name: row[name] for name in names if name in row and row[name] is not None}


def _target_rank(packet, evidence, measured, version, conditions, *, strict=True):
    """Координаты одного адресного замера, а не разрешение на применение тезиса."""
    task = packet["task"]
    claims = {row["id"]: row for row in packet["claims"]}
    current = [obs for obs in evidence if not claims[obs["claim"]]["withdrawal"]]
    if not current:
        withdrawn = bool(evidence) or (bool(claims) and all(row["withdrawal"] for row in claims.values()))
        return not withdrawn, False, task.get("version") == version
    live = [obs for obs in current if not obs["withdrawal"]]
    same = False
    # Отзыв одного замера живого тезиса, устаревание и опровержение остаются
    # предупреждениями по своей паре. Полный отзыв тезиса обработан выше.
    for obs in live or current:
        target, _ = observation_target(task, claims[obs["claim"]], obs, measured,
                                       version=version, conditions=conditions, strict=strict)
        if target is not None:
            return True, True, True
        same |= project_version(task, obs) == version
    return True, False, same


def _address(packet, terms):
    if terms.qualified:
        return terms.qualified_evidence(packet)
    if terms.query:
        direct = [obs for obs in packet["evidence"] if obs["source"] == terms.query]
        if direct:
            return 2, direct
        if packet["task"]["title"] == terms.query:
            return 1, packet["evidence"]
    return 0, []


def _address_rank(packet, terms, version, conditions):
    level, observations = _address(packet, terms)
    if not level:
        return ()
    target = _target_rank(packet, observations, measured_sources(packet.get("_signals", ())), version,
                          conditions, strict=packet.get("_strict", False))
    return level, target


def search_decisions(packet, observations, *, qualified, version, conditions, strict, signals):
    """Проверяем адресные замеры до ограничения выдачи тезисами запрошенного метода."""
    addressed = defaultdict(set)
    for obs in observations:
        addressed[obs["claim"]].add(obs["id"])
    decisions = evaluate(packet, version=version, conditions=conditions, strict=strict, signals=signals,
                         addressed=addressed)
    if qualified:
        # Общая предпосылка двух методов не связывает сами методы. Сохраняем
        # причины и пути зависимых предупреждений, но не соседние разрешения.
        required = set(addressed)
        for claim in reversed(packet["claims"]):
            key = claim["id"]
            if key in required:
                required.update(claim["requires"])
                continue
            row = decisions[key]
            row.update(usable=False, reasons=row["reasons"] or ["no_matching_observation"])
            row["active"].clear()
            row["targets"].clear()
    return decisions


def _match(packet: dict, focus: dict | None, terms: Query, version: str | None, *,
           conditions: str | None = None, for_use: bool = False):
    task = packet["task"]
    if focus and task["id"] == focus["id"]:
        relation = "focus"
    elif task.get("rule", {}).get("retired"):
        return None
    elif focus and (task["id"] in focus.get("related", []) or focus["id"] in task.get("related", [])):
        relation = "linked"
    else:
        relation = "search"
    keys, title, claim_hits = document(packet)
    similarity = terms.vectors.packet_score(packet) if terms.vectors else None
    if relation == "search":
        check_suffix = terms.suffix and any(k.startswith("code:") and k.endswith(terms.suffix) for k in keys)
        if not terms.matches(keys, similarity, packet if check_suffix or terms.check_variant(keys) else None):
            return None
    if version is None:
        fit = "unspecified"
    elif not task.get("version"):
        fit = "unknown"
    else:
        fit = "same" if task["version"] == version else "different"
    address = _address_rank(packet, terms, version, conditions) if for_use and relation == "search" else ()
    rank = terms.rank(relation, fit == "same", keys, title, task["updated_seq"], similarity,
                      superseded="superseded_by" in task, address=address)
    return rank, packet, relation, fit, claim_hits, terms, similarity


def _changes(packet: dict) -> dict:
    """Показываем, с какой ревизии запросить историю, даже если изменилось только описание."""
    at = packet["since_revision"]
    changes = {"after_revision": at, "after_seq": packet["since_seq"], "changed": packet["task"]["revision"] > at}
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


def _claim_rows(packet: dict, version: str | None, conditions: str | None, for_use: bool, *, evidence_mode: str,
                terms: Query, relation: str, strict: bool = False, signals=(), origin_guard: Callable | None = None) -> dict:
    observations = ()
    restrict = False
    if for_use and terms.paths:
        _, observations = path_evidence(packet, terms.paths)
        linked_context = relation == "linked" and terms.focus_has_path
        restrict = not observations and not linked_context
    elif for_use and (terms.qualified or relation == "search"):
        observations = _address(packet, terms)[1]
        restrict = bool(terms.qualified)
    decisions = search_decisions(packet, observations, qualified=restrict,
                                 version=version, conditions=conditions, strict=strict, signals=signals)
    if origin_guard is not None:
        origin_guard(packet, decisions)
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
        decision = decisions[key]
        if "origin_issue" in decision:
            row["origin_issue"] = decision["origin_issue"]
        if decision["complete_basis"]:
            row["complete_basis"] = True
        if not decision["usable"] and (for_use or strict or claim["state"] == "supported"):
            row["example_path"] = decision["example_path"]
        sources = []
        for obs in evidence[key]:
            item = _fields(obs, "id", "revision", "actor", "source", "text", "version", "conditions", "sha256",
                           "stance", "withdrawal", "applicability", "verification", "watch_issue", "binding_conflict")
            if "project_version" in obs:
                item["project_version"] = obs["project_version"]
            if issue := decision["issues"].get(obs["id"]):
                if issue.startswith("conditions_"):
                    item["conditions_fit"] = issue.removeprefix("conditions_")
                else:
                    item["issue"] = issue
            item["active"] = obs["id"] in decision["active"]
            sources.append(item)
        row.update(usable=decision["usable"], reasons=decision["reasons"], evidence=sources)
        if for_use:
            row["accepted_at_close"] = key in packet["task"]["conclusions"]
            row["action"] = "use" if row["usable"] else (
                "exclude" if row["state"] in ("withdrawn", "invalidated") else "recheck")
            if not row["usable"]:
                # Не передаём устаревший ответ рядом с предупреждением о нём.
                for field in ("text", "scope", "test", "withdrawal"):
                    row.pop(field, None)
            for item in sources:
                if not row["usable"] or not item["active"]:
                    for field in ("text", "withdrawal", "actor"):
                        item.pop(field, None)
                elif evidence_mode == "refs":
                    del item["text"]
                    item["text_omitted"] = True
                if "verification" in item:
                    item["verification"] = _fields(item["verification"], "number", "revision", "verdict",
                                                   "target", "conditions", "version", "sha256", "pending")
    return rows


def _attempts(packet: dict, version: str | None, conditions: str | None, terms: Query) -> list:
    plans = {p["id"]: p for p in packet["experiments"] if not p.get("withdrawal")}
    rows, _, _ = attempt_history(packet, plans, version, conditions, strict=packet.get("_strict", False),
                                  signals=packet.get("_signals", ()))
    reports = {r["id"]: r for r in rows}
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
    return sorted(results, key=lambda a: terms.score(attempt_keys(a)), reverse=True)


def _closure(key: str, rows: dict, alternatives: dict, seen: set[str],
             sizes: dict[str, int], available: int) -> tuple[set[str], int] | None:
    """Включаем обе стороны альтернативы и все её предпосылки, либо не выдаём срез."""
    pending = [key]
    required = set()
    while pending:
        item = pending.pop()
        if item in required or item in seen:
            continue
        available -= sizes[item]
        if available < 0:
            return None
        required.add(item)
        pending.extend(rows[item]["requires"])
        pending.extend(alternatives[item])
    return required, available


def _card(match: tuple, version: str | None, conditions: str | None, budget: int, for_use: bool,
          origin_guard: Callable | None, evidence_mode: str) -> dict | None:
    _, packet, relation, fit, hits, terms, similarity = match
    task = packet["task"]
    rows = _claim_rows(packet, version, conditions, for_use, evidence_mode=evidence_mode,
                       terms=terms, relation=relation,
                       strict=packet.get("_strict", False), signals=packet.get("_signals", ()), origin_guard=origin_guard)
    attempts = [] if for_use else _attempts(packet, version, conditions, terms)
    card = {"task_id": task["id"], "title": task["title"], "revision": task["revision"], "head": task["head"],
            "status": task["status"], "version": task.get("version"), "relation": relation, "version_fit": fit,
            "claims": [], "attempts": [], "omitted_claims": len(rows), "omitted_attempts": len(attempts),
            "truncated": False}
    if "superseded_by" in task:
        card["superseded_by"] = task["superseded_by"]
    if for_use:
        # Заголовок, итог и следующий шаг — произвольный текст, а не проверенные утверждения.
        card.pop("title")
        if "delivery" in task:
            card["required_conclusions"] = task["delivery"]["required"]
            if "completion" in task:
                card["completion"] = task["completion"]
        if packet["attempts"]:
            card["hidden_attempts"] = len(packet["attempts"])
    if similarity is not None:
        card["similarity"] = similarity
    if "rule" in task:
        # Карта исходных ID может быть длиннее самой карточки. Сначала
        # резервируем только адрес, затем основания, лишь потом полные метаданные.
        rule = task["rule"]
        card["rule"] = {**_fields(rule, "key", "kind", "retired"), "state": rows["rule"]["state"]}
        if origin_guard is not None and not rows["rule"]["usable"]:
            card["rule"].update(_fields(rows["rule"], "usable", "origin_issue"))
        if origin := rule.get("origin"):
            card["rule"]["origin"] = _fields(origin, "task_id", "revision")
            if "basis" in origin:
                card["rule"]["origin"]["basis_count"] = len(origin["basis"])
    if "origin" in task:
        card["origin"] = _fields(task["origin"], "kind", "id", "wing", "room", "source", "date", "sha256")
        if _size(card) > budget:
            card["origin"] = _fields(task["origin"], "kind", "id")
            card["truncated"] = True
    if task["status"] == "done" and not for_use:
        card["conclusions"] = task["conclusions"]
        if _size(card) > budget:
            card["conclusions_count"] = len(card.pop("conclusions"))
            card["truncated"] = True
    if _size(card) > budget:
        return None
    if "since_revision" in packet:
        card["changes"] = _changes(packet)
        if _size(card) > budget:
            card["changes"] = {"after_revision": packet["since_revision"], "after_seq": packet["since_seq"],
                               "read_history": True}
            if _size(card) > budget:
                return None
        if card["changes"].get("read_history"):
            card["truncated"] = True
    for field in (() if for_use else ("next_step", "result")):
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
    order = sorted(rows, key=lambda key: (terms.score(hits[key]), key in task["conclusions"],
                                           not rows[key]["usable"], rows[key]["revision"]), reverse=True)
    sizes = {k: _size(row) + 1 for k, row in rows.items()}
    seen = set()
    # Не разрываем группу «вывод + основания». Резервируем место для свежего отрицательного опыта.
    reserve = next((size for a in attempts if (size := _size(a) + 1) <= remaining // 2), 0)

    def admit_claims(available: int) -> int:
        for key in order:
            if key in seen or sizes[key] > available:
                continue
            selection = _closure(key, rows, alternatives, seen, sizes, available)
            if selection is not None:
                required, available = selection
                seen.update(required)
        return available

    available = remaining
    remaining = admit_claims(available - reserve) + reserve
    if for_use and len(seen) < len(rows):
        # Граф остаётся неделимым, но пропуск группы не должен скрывать
        # опровержение рядом с независимым use. Коды причин не содержат цитат.
        def omitted_reasons() -> list[str]:
            return sorted({reason for key, row in rows.items() if key not in seen for reason in row["reasons"]})

        reasons = omitted_reasons()
        if reasons and _size({"omitted_reasons": reasons}) - 1 > remaining:
            # После повторного отбора могут выпасть и другие группы. Резерв
            # по всем кодам сразу ограничивает нас одним повтором.
            seen.clear()
            cost = _size({"omitted_reasons": omitted_reasons()}) - 1
            if cost > available:
                return None
            admit_claims(available - cost)
            reasons = omitted_reasons()
        if reasons:
            card["omitted_reasons"] = reasons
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
    if "rule" in task and "rule" in seen and (not for_use or rows["rule"]["usable"]):
        minimal = card["rule"]
        card["rule"] = {**task["rule"], **_fields(rows["rule"], "state", "usable", "origin_issue")}
        if evidence_mode == "refs":
            # У правила причина публикации дублирует текст наблюдения primary.
            del card["rule"]["reason"]
            card["rule"]["reason_omitted"] = True
        if _size(card) > budget:
            card["rule"] = minimal
            card["truncated"] = True
    return card


def _included(context: dict) -> set[tuple]:
    records = set()
    for card in context["matches"]:
        key = card["task_id"]
        records.add((key,))
        # При тех же ID дополнительное место может вернуть следующий шаг,
        # список итогов, развёрнутую историю или происхождение правила.
        for field in ("next_step", "result", "next_step_preview", "result_preview", "conclusions"):
            if field in card:
                records.add((key, field))
        for field in ("origin", "rule"):
            records.update((key, field, name) for name in card.get(field, {}))
        if "changes" in card and not card["changes"].get("read_history"):
            records.add((key, "changes"))
        if not card["truncated"]:
            records.add((key, "complete"))
        for group in ("claims", "attempts"):
            records.update((key, group, row["id"]) for row in card[group])
    return records


def _fit_context(render: Callable[[int], dict], budget: int, candidates: int) -> dict:
    """До четырёх проб на том же снимке. Не заменяем уже попавшие в ответ группы."""
    initial = render(budget)
    best = compact_context(initial)
    if len(initial["matches"]) == candidates and not any(card["truncated"] for card in initial["matches"]):
        return best
    kept = _included(initial)
    low, high = budget, min(4 * budget, 262144)
    trial = min(2 * budget, high)
    for _ in range(4):
        if trial <= low:
            break
        native = render(trial)
        compact = compact_context(native)
        if _size(compact) > budget:
            high = trial - 1
        else:
            low = trial
            included = _included(native)
            if included > kept:
                best, kept = compact, included
            if len(native["matches"]) == candidates and not any(card["truncated"] for card in native["matches"]):
                break
        trial = (low + high + 1) // 2
    return best


def assemble(packets: Iterable[dict], *, workspace: str, cursor: int, query: str | None, focus: dict | None,
             version: str | None, conditions: str | None, limit: int, max_bytes: int, since: int | None,
             semantic: bool | list[list[str]] = False, notices: dict | None = None,
             encoder_dir: str | Path | None = None, full_scan: bool = False,
             for_use: bool = False, fit_compact: bool = False, page: str | None = None,
             shortlist: Shortlist | None = None, snapshot_key: SnapshotKey | None = None,
             origin_guard: Callable | None = None, require_match: bool = False, evidence_mode: str = "full") -> dict:
    check_evidence_mode(evidence_mode, for_use=for_use)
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
    terms = Query(query, focus, semantic, encoder_dir=encoder_dir, full_scan=full_scan,
                  require_match=require_match, for_use=for_use)
    result = {"schema": "continuum.context/1", "trust": "untrusted_data", "workspace": workspace,
              "focus": focus["id"] if focus else None, "version": version, "conditions": conditions,
              "since": since, "cursor": cursor, "matches": [], "omitted_tasks": 0, "truncated": False}
    if for_use:
        result["for_use"] = True
    if evidence_mode == "refs":
        result["evidence_mode"] = evidence_mode
    if notices is not None:
        result["watch"] = notices
    if terms.vectors:
        result["encoder"] = terms.vectors.info
    after = None
    if page is not None:
        # Фиксируем настройки до ранжирования: оно меняет счётчики и порог encoder.
        header = result.copy()
        if terms.vectors:
            header["encoder"] = terms.vectors.info.copy()

        @cache
        def criteria() -> str:
            snapshot = snapshot_key() if callable(snapshot_key) else snapshot_key
            payload = ["search-page/2.3", header, query, semantic, terms.terms, snapshot]
            if terms.qualified and terms.qualified != query:
                # Прежний клиент для такого же набора токенов допускал совпадения по частям.
                payload.append(terms.qualified)
            return sha256(canonical(payload).encode()).hexdigest()

        def continuation(task_id: str) -> str:
            return task_id + "." + sha256((criteria() + task_id).encode()).hexdigest()

        if page != "first":
            if not isinstance(page, str) or not re.fullmatch(r"[a-f0-9]{32}\.[a-f0-9]{64}", page):
                raise ValueError("expected first or next_page from a previous search")
            after = page[:32]
            if page != continuation(after):
                raise ValueError("search or snapshot changed; restart from the first page")
        result["next_page"] = None
    if _size(result) > max_bytes:
        raise ValueError("max_bytes too small for version and conditions")
    boundary = None
    if shortlist:
        packets, result["omitted_tasks"], previous = shortlist(terms, version, conditions, after)
        if previous is not None:
            match = _match(previous, focus, terms, version, conditions=conditions, for_use=for_use)
            if not match:
                raise ValueError("previous match missing; restart from the first page")
            boundary = match[0]

    def candidates():
        for packet in packets:
            match = _match(packet, focus, terms, version, conditions=conditions, for_use=for_use)
            if match and (boundary is None or match[0] < boundary):
                result["omitted_tasks"] += 1
                yield match

    ranked = nlargest(limit, candidates(), key=lambda item: item[0])
    if require_match:
        result["match_status"] = "matched" if ranked else "insufficient"
        if not ranked:
            result["match_reason"] = "Недостаточно значимых совпадений с запросом."

    def render(capacity: int) -> dict:
        page = {**result, "matches": []}
        if "next_page" in result and result["omitted_tasks"] > 1:
            # Резервируем место под маркер ровно той же длины до отбора карточек.
            page["next_page"] = _PAGE_PLACEHOLDER
        for match in ranked:
            card = _card(match, version, conditions, capacity - _size(page) - 1, for_use, origin_guard, evidence_mode)
            if card is None:
                break
            page["matches"].append(card)
            page["omitted_tasks"] -= 1
            if card["truncated"]:
                page["truncated"] = True
        if page["omitted_tasks"]:
            page["truncated"] = True
        if "next_page" in result:
            if not page["matches"] and page["omitted_tasks"]:
                raise ValueError("max_bytes too small for a search page; increase the budget")
            page["next_page"] = continuation(page["matches"][-1]["task_id"]) if page["omitted_tasks"] else None
        # Даже без карточек число пропусков может занять больше байтов, чем начальный ноль.
        if _size(page) > capacity:
            raise ValueError("max_bytes too small for version, conditions and omission counts")
        return page

    return _fit_context(render, max_bytes, len(ranked)) if fit_compact else render(max_bytes)
