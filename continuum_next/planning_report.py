"""Постраничное объяснение совета, без текстов из журнала."""
from __future__ import annotations

from .ledger import canonical

_LIMIT = 24576


def _size(value):
    return len(canonical(value).encode())


def _fields(row, keys):
    return {key: row[key] for key in keys if key in row}


def explain(result, observations, offset, snapshot):
    """Расчёт уже завершён. Курсор адресует только строки объяснения."""
    for row in result["ranked"]:
        row.pop("text", None)
        row.pop("outcomes", None)
    result["attempts"] = [_fields(a, ("id", "status", "experiment", "outcome", "evidence_id", "revision",
                                     "reasons", "retry_requested", "excludes")) for a in result["attempts"]]
    warning_keys = ("reason", "issue", "attempt", "experiment", "method", "source_digest", "hypothesis")
    result["warnings"] = [_fields(w, warning_keys) for w in result["warnings"]]
    result["observations"] = observations
    result.pop("watch", None)
    groups = [(result, name) for name in ("ranked", "skipped", "attempts", "warnings", "remaining_hypotheses",
                                         "excluded_hypotheses", "hypothesis_states")]
    if "history_effect" in result:
        groups.extend((result["history_effect"], key) for key in ("excluded_by_attempts", "skipped_as_repeat"))
    groups.append((result, "observations"))
    totals = {name: len(container[name]) for container, name in groups}
    total = sum(totals.values())
    if offset > total:
        raise ValueError("offset exceeds planning report size")
    result.update(snapshot=snapshot, offset=offset, next_offset=None, totals=totals)
    rows = []
    for container, name in groups:
        content = container[name]
        rows.append((container, name, content))
        container[name] = {} if isinstance(content, dict) else []
    # Резервируем максимум длины курсора. Поштучное кодирование избегает
    # квадратичного пересчёта длины страницы на больших журналах.
    remaining = _LIMIT - _size(result) - len(str(total))
    cursor, skip = offset, offset
    for container, name, content in rows:
        if skip >= len(content):
            skip -= len(content)
            continue
        page = container[name]
        for key in content:
            if skip:
                skip -= 1
                continue
            is_map = isinstance(content, dict)
            size = (_size({key: content[key]}) - 2 if is_map else _size(key)) + bool(page)
            if size > remaining:
                if cursor == offset:
                    raise ValueError("one planning row exceeds the response budget")
                result["next_offset"] = cursor
                return result
            if is_map:
                page[key] = content[key]
            else:
                page.append(key)
            remaining -= size
            cursor += 1
    return result
