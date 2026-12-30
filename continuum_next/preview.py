"""Страницы уже проверенной проекции. В курсор входит отпечаток целого результата."""
from __future__ import annotations

from .ledger import canonical
from .store import ConflictError


def preview_page(report: dict, offset: int, digest: str | None,
                 groups: tuple[str, ...] = ("tasks",), *, max_bytes: int = 24576) -> dict:
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    if type(max_bytes) is not int or not 1024 <= max_bytes <= 24576:
        raise ValueError("max_bytes must be 1024..24576")
    if offset and not digest:
        raise ValueError("pin the preview digest for the next page")
    if digest is not None and digest != report["digest"]:
        raise ConflictError("review changed; restart from the first page")
    totals = {name: len(report[name]) for name in groups}
    total = sum(totals.values())
    if offset > total:
        raise ValueError("offset exceeds the number of records")
    result = {**report, **{name: [] for name in groups}, "next_offset": None}
    if len(groups) > 1:
        result["totals"] = totals
    start, count = 0, 0
    for name in groups:
        for index in range(max(0, offset - start), totals[name]):
            if count == 20:
                return result
            result[name].append(report[name][index])
            position = offset + count + 1
            result["next_offset"] = position if position < total else None
            required = len(canonical(result).encode())
            if required > max_bytes:
                if not count:
                    raise ValueError(f"one preview record requires {required} UTF-8 bytes; increase max_bytes or use local CLI")
                result[name].pop()
                result["next_offset"] = position - 1
                return result
            count += 1
        start += totals[name]
    if not count and (required := len(canonical(result).encode())) > max_bytes:
        raise ValueError(f"preview header requires {required} UTF-8 bytes")
    return result
