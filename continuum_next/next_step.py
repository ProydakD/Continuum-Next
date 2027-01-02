"""Адресная передача для применения. Произвольный текст журнала остаётся в истории."""
from __future__ import annotations

from collections import defaultdict
from functools import cache
from hashlib import sha256
import re

from . import impact, search_index
from .applicability import flag
from .freshness import UNUSABLE
from .ledger import canonical, require_text
from .lineage import origin_guard
from .planning import attempt_history
from .store import ConflictError, _compare_checkpoint, _workspace_heads


_SECTIONS = ("warnings", "failures", "decisions")


def _digest(obj):
    return sha256(canonical(obj).encode()).hexdigest()


def _warning_observation(claim, row, evidence):
    """Ссылаемся только на единственную причину в конечном узле пути."""
    reason = row["reasons"][0]
    if reason in ("stale", "contested") and claim["conflicts_with"]:
        # У конфликта альтернатив нет одного локального основания.
        return None

    def explains(obs):
        state = obs.get("applicability")
        counter = obs["stance"] == "contradicts"
        if reason == "stale":
            # В Ledger устаревший контрпример блокирует даже свежую поддержку.
            return state == "stale" and (counter or not claim["support_sources"])
        if reason == "invalidated":
            return state == "invalidated" and not counter
        if reason == "contested":
            return counter and state not in UNUSABLE
        if reason == "watch_unconfirmed":
            return not counter and obs.get("watch_issue")
        return row["issues"].get(obs["id"]) == reason

    matches = [obs for obs in evidence if not obs["withdrawal"] and explains(obs)]
    return matches[0] if len(matches) == 1 else None


def _claims(packet, rows, targets=None):
    task = packet["task"]
    required = task.get("delivery", {}).get("required", [])
    if targets is not None:
        targets = set(targets)
        for claim in reversed(packet["claims"]):
            if claim["id"] in targets:
                targets.update(claim["requires"])
    sources = defaultdict(list)
    causes = {}
    for obs in packet["evidence"]:
        sources[obs["claim"]].append(obs)
    for claim in packet["claims"]:
        key = claim["id"]
        row = rows[key]
        if targets is not None and key not in targets:
            if key in required:
                yield "warnings", dict(claim=key, action="recheck", path=[key], reasons=["outside_target"])
            continue
        if row["usable"]:
            active = [obs for obs in sources[key] if obs["id"] in row["active"]]
            item = dict(claim=key, action="use", text=claim["text"], reason="supported",
                        accepted_at_close=key in task["conclusions"], requires=claim["requires"],
                        basis=[dict(id=o["id"], source=o["source"], revision=o["revision"]) for o in active])
            if claim.get("scope"):
                item["scope"] = claim["scope"]
            yield "decisions", item
        else:
            action = "exclude" if claim["state"] in ("withdrawn", "invalidated") else "recheck"
            item = dict(claim=key, action=action, reasons=row["reasons"], path=row["example_path"])
            if "origin_issue" in row:
                item["origin_issue"] = row["origin_issue"]
            else:
                # В журнале предпосылки всегда идут раньше зависимых выводов.
                terminal = row["example_path"][-1]
                if key == terminal:
                    causes[key] = _warning_observation(claim, row, sources[key])
                if obs := causes.get(terminal):
                    item["basis"] = dict(id=obs["id"], source=obs["source"], revision=obs["revision"])
            yield "warnings", item
    for key in required:
        if key not in rows:
            yield "warnings", dict(claim=key, action="recheck", path=[key], reasons=["missing_required"])


def _failures(packet, version, conditions, signals):
    plans = {p["id"]: p for p in packet["experiments"] if not p.get("withdrawal")}
    attempts, _, alerts = attempt_history(packet, plans, version, conditions, strict=True, signals=signals)
    for row in attempts:
        if row["status"] == "failed":
            yield dict(attempt=row["id"], revision=row["revision"], reasons=row["reasons"],
                       guidance="compare_conditions" if row["reasons"] else "avoid_repeat")
    for alert in alerts:
        yield {key: alert[key] for key in ("reason", "attempt", "experiment", "attempts") if key in alert}


def _next_check(packet, warnings):
    if warnings:
        warning = next((w for w in warnings if w["action"] == "recheck"), warnings[0])
        if issue := warning.get("origin_issue"):
            return dict(operation="review", task_id=issue["task_id"], claim=issue["claim"])
        return dict(operation="review", claim=warning["path"][-1])
    if packet["task"]["next_step"]:
        return dict(operation="inspect_proposal", verified=False, field="next_step")
    return dict(operation="inspect_basis")


def _groups(packet, items, failures):
    """Компоненты обязательных связей неделимы, даже при нескольких уровнях DAG."""
    links = defaultdict(set)
    for claim in packet["claims"]:
        key = claim["id"]
        for other in claim["requires"] + claim.get("alternatives", []):
            links[key].add(other)
            links[other].add(key)
    required = packet["task"].get("delivery", {}).get("required", [])
    for key in required[1:]:
        links[key].add(required[0])
        links[required[0]].add(key)
    entries = {item["claim"]: (section, item) for section, item in items}
    order = {key: i for i, key in enumerate(entries)}
    seen = set()
    groups = [[("failures", row)] for row in failures]
    for start in entries:
        if start in seen:
            continue
        pending, group = [start], []
        while pending:
            key = pending.pop()
            if key not in seen:
                seen.add(key)
                group.append(key)
                pending.extend(other for other in links[key] if other in entries and other not in seen)
        groups.append([entries[key] for key in sorted(group, key=order.get)])
    groups.sort(key=lambda group: min(_SECTIONS.index(section) for section, _ in group))
    return groups


def _page(result, groups, cursor, max_bytes, *, binding, conn, signals, seq):
    """Курсор страницы фиксирует срез, курсор дельты запрашивает его замену целиком."""
    state = _digest([result, groups, signals])

    @cache
    def snapshot():
        return _digest([binding, _workspace_heads(conn, result["workspace"]), state])

    def page(offset, *, measure=False):
        # При подборе размера достаточно длины маркера. Читаем все головы
        # только при выдаче или проверке реального продолжения.
        token = "0" * 64 if measure else _digest([snapshot(), offset])
        return f"p.{offset}." + token

    def delta(at, digest):
        return f"d.{at}.{digest}." + _digest([binding, at, digest])

    offset = 0
    if cursor is not None:
        if not isinstance(cursor, str) or len(cursor) > 256:
            raise ValueError("invalid next_step cursor")
        if match := re.fullmatch(r"p\.([0-9]{1,19})\.[0-9a-f]{64}", cursor):
            offset = int(match[1])
            if offset >= len(groups) or cursor != page(offset):
                raise ValueError("search or snapshot changed; restart next_step")
        elif match := re.fullmatch(r"d\.([0-9]{1,19})\.([0-9a-f]{64})\.[0-9a-f]{64}", cursor):
            at = int(match[1])
            if at > seq or cursor != delta(at, match[2]):
                raise ValueError("cursor does not match the query or workspace; restart next_step")
            same = state == match[2]
            result["delta"] = dict(after_seq=at, mode="unchanged" if same else "replace")
            if same:
                groups = []
        else:
            raise ValueError("invalid next_step cursor")
    total = {section: 0 for section in _SECTIONS}
    for group in groups:
        for section, _ in group:
            total[section] += 1
    result.update(offset=offset, totals=total, cursor=delta(seq, state), truncated=bool(offset))

    for index in range(offset, len(groups)):
        group = groups[index]
        for section, item in group:
            result[section].append(item)
        if index + 1 < len(groups):
            result.update(next_page=page(index + 1, measure=True), truncated=True, cursor=None)
        else:
            result.update(next_page=None, truncated=bool(offset), cursor=delta(seq, state))
        required = len(canonical(result).encode())
        if required > max_bytes:
            if index == offset and "delta" in result:
                # У продолжения по p. нет заголовка начального сравнения d.
                required = len(canonical({k: v for k, v in result.items() if k != "delta"}).encode())
            for section, _ in group:
                result[section].pop()
            result.update(next_page=page(index), truncated=True, cursor=None)
            if index == offset:
                if cursor == result["next_page"]:
                    raise ValueError(f"next_step group requires {required} UTF-8 bytes; increase max_bytes "
                                     "or read context --for-use --require-origin at the same target")
                result.update(minimum_bytes=required, next_page=None,
                              read_more="use --strict context --task ID --for-use --require-origin at same target")
                if required <= 24576:
                    result["resume"] = page(index)
            break
    if (required := len(canonical(result).encode())) > max_bytes:
        raise ValueError(f"increase max_bytes to {required} for next_step binding and continuation")
    return result


def next_step(store, workspace, *, query: str, version: str, conditions: str, max_bytes: int = 4096,
              cursor: str | None = None, case_sensitive: bool = True, full_scan: bool = False,
              explain: bool = False, target_only: bool = False) -> dict:
    workspace = store._validate_workspace(workspace)
    query = require_text(query, "query", 500)
    version = require_text(version, "version", 128)
    conditions = require_text(conditions, "conditions", 500)
    flag(case_sensitive, "case_sensitive")
    flag(full_scan, "full_scan")
    flag(explain, "explain")
    flag(target_only, "target_only")
    if type(max_bytes) is not int or not 1024 <= max_bytes <= 24576:
        raise ValueError("max_bytes must be 1024..24576")
    result = dict(schema="continuum.next-step/1", trust="untrusted_data", workspace=workspace,
                  version=version, conditions=conditions, strict=True, require_origin=True,
                  task=None, match_status="insufficient", next_check=dict(operation="refine_query"),
                  decisions=[], warnings=[], failures=[], truncated=False, next_page=None)
    signals = store._observe()
    groups = []
    with store._tx() as conn:
        pending, notices = store._pending(conn, workspace, signals, full_scan=full_scan)
        if notices:
            result["watch_digest"] = notices["digest"]

        def guard(packet):
            store._restrict_context(conn, packet, signals)
            packet.update(_strict=True, _signals=signals)

        check_origin = origin_guard(store, conn, version=version, conditions=conditions,
                                    strict=True, signals=signals, pending=pending)
        match, omitted, encoder = search_index.step_matches(
            conn, workspace, lambda key: store._packet(conn, workspace, key, pending),
            query=query, version=version, conditions=conditions, guard=guard, origin_guard=check_origin,
            case_sensitive=case_sensitive, full_scan=full_scan,
            refresh=set(pending) | impact.scoped_tasks(conn, workspace), encoder_dir=store.encoder_dir)
        if encoder:
            result["encoder"] = encoder
        if match:
            packet, assessment = match.packet, match.assessment
            rows = assessment.decisions
            if explain:
                result["explanation"] = assessment.explanation
            task = packet["task"]
            ref = dict(task_id=task["id"], revision=task["revision"], head=task["head"],
                       status=task["status"], recorded_version=task.get("version"))
            if "superseded_by" in task:
                ref["superseded_by"] = task["superseded_by"]
            if "completion" in task:
                ref["completion"] = task["completion"]
            result.update(match_status="matched", task=ref, other_matches=omitted)
            items = list(_claims(packet, rows, assessment.targets if target_only else None))
            result["next_check"] = _next_check(packet, [row for section, row in items if section == "warnings"])
            groups = _groups(packet, items, _failures(packet, version, conditions, signals))
            _compare_checkpoint(task, conn)
            saved = task.get("checkpoint_origin", {})
            changes = [key for key in ("checkout_changed", "head_changed") if saved.get(key)]
            if changes:
                # Отдельная группа предупреждает о передаче, сохраняя проверенные выводы.
                groups.insert(0, [("warnings", dict(reason=key)) for key in changes])
                if result["next_check"]["operation"] == "inspect_proposal":
                    result["next_check"] = dict(operation="inspect_handoff", verified=False)
        else:
            result["match_reason"] = "no_matching_source" if "/" in query or "\\" in query else "weak_or_no_match"
            if explain:
                result["explanation"] = {"reason": result["match_reason"]}
        if store.watch:
            # При первом чтении зарегистрированная задача уже отклонила все
            # выводы и объясняет причину. Продолжение требует прежнего профиля.
            rejected = match and match.packet.get("profile_issue") == "delivery_profile_changed"
            if cursor is not None or not rejected:
                store.watch.check_profile()
            if signals != store._observe():
                raise ConflictError("watch changed during next_step; restart from the first page")
        binding = _digest(["step-search/2.5", result["schema"], store._reader_binding(conn), workspace,
                           query, case_sensitive, version, conditions, explain, target_only, encoder])
        return _page(result, groups, cursor, max_bytes, binding=binding,
                     conn=conn, seq=search_index._cursor(conn, workspace),
                     signals=signals)
