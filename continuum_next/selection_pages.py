"""Страницы уже проверенного выбора и адресных цитат. Границы считаются в UTF-8."""
from hashlib import sha256
import re

from .ledger import canonical, identifier


CLAIM_GROUPS = ("included", "excluded", "basis")


def _size(value) -> int:
    return len(canonical(value).encode())


def _digest(value) -> str:
    return sha256(canonical(value).encode()).hexdigest()


def snapshot(store, conn, task, signals, *, live, origins=(), selection=None) -> str:
    """Два разрешённых выбора могут совпадать по тексту при разных головах источников."""
    return _digest(dict(
        reader=store._reader_binding(conn), workspace=task["workspace"], task_id=task["id"],
        revision=task["revision"], head=task["head"], live=live,
        signals=signals, origins=origins, selection=selection,
    ))


def omit_quotes(result: dict) -> None:
    result["evidence_mode"] = "refs"
    for group in CLAIM_GROUPS:
        for claim in result[group]:
            for key in ("evidence", "inapplicable"):
                for observation in claim.get(key, ()):
                    if "text" in observation:
                        del observation["text"]
                        observation["text_omitted"] = True


def quotes(records: dict, evidence_ids: list[str], *, live: bool) -> dict:
    """Живые тексты извлекаем из разрешённой проекции, а не из исходного журнала."""
    if not isinstance(evidence_ids, list) or not 1 <= len(evidence_ids) <= 16:
        raise ValueError("expected 1..16 evidence_ids")
    if len({identifier(key) for key in evidence_ids}) != len(evidence_ids):
        raise ValueError("duplicate evidence_ids")
    if live:
        task = records
        allowed = {obs["id"]: dict(id=obs["id"], claim=row["id"], text=obs["text"])
                   for group in ("included", "basis") for row in records[group]
                   for obs in row.get("evidence", ()) if "text" in obs}
    else:
        task = dict(records["task"], task_id=records["task"]["id"])
        allowed = {obs["id"]: dict(id=obs["id"], claim=obs["claim"], text=obs["text"])
                   for obs in records["evidence"]}
    if not all(key in allowed for key in evidence_ids):
        raise ValueError("requested evidence is unavailable at this revision and target")
    result = {key: task[key] for key in ("task_id", "revision", "head", "watch") if key in task}
    return dict(result, trust="untrusted_data", evidence=[allowed[key] for key in evidence_ids])


def pack_selection(result, *, snapshot, live, page, max_bytes, revision=None, watch_digest=None):
    mode = result.setdefault("evidence_mode", "full")
    request = dict(revision=revision, watch_digest=watch_digest, mode=mode)
    if live and "joint" not in result:
        # У 2.14.0 в inapplicable мог быть текст. При том же снимке
        # смещение фрагмента старой проекции больше не адресует тот же JSON.
        request["projection"] = "selected-pairs/2"
    return pack(result, snapshot=snapshot, live=live, page=page, max_bytes=max_bytes, request=request)


def pack(result: dict, *, snapshot: str, live: bool, page: str, max_bytes: int, request: dict) -> dict:
    """Сначала целые узлы. Только слишком крупный узел разрезаем по символам canonical JSON."""
    if type(max_bytes) is not int or not 1024 <= max_bytes <= 24576:
        raise ValueError("max_bytes must be an integer in 1024..24576")
    selection = "included" in result
    groups = CLAIM_GROUPS if selection else ("evidence",)
    schema = "continuum.selection-page/1" if selection else "continuum.evidence-page/1"
    rows = [(group, row) for group in groups for row in result[group]]
    binding = _digest([schema, snapshot, request, max_bytes])

    def continuation(index, offset=0):
        if index == len(rows):
            return None
        return f"{index}.{offset}." + _digest([binding, index, offset])

    start = offset = 0
    if page != "first":
        match = isinstance(page, str) and re.fullmatch(r"([0-9]{1,19})\.([0-9]{1,19})\.[0-9a-f]{64}", page)
        if not match:
            raise ValueError("expected first or next_page; restart with the first page")
        start, offset = map(int, match.groups())
        if start >= len(rows) or continuation(start, offset) != page:
            raise ValueError("request or snapshot changed; restart with the first page")

    header = {key: value for key, value in result.items() if key not in groups}
    header.update(schema=schema, snapshot=snapshot, live=live, offset=start, complete=False, next_page=None)
    header.update({group: [] for group in groups})
    if not offset:
        # У последнего узла исчезает курсор. Проверяем всю оставшуюся страницу
        # до подбора границы, в том числе когда узел короче самого курсора.
        remaining = {group: [] for group in groups}
        for group, row in rows[start:]:
            remaining[group].append(row)
        complete = start == 0 and result.get("evidence_mode") != "refs"
        tail = dict(header, complete=complete, **remaining)
        minimum = _size(tail)
        if minimum <= max_bytes:
            return tail

        used = _size(header) - _size(None)
        for index in range(start, len(rows) - 1):
            group, row = rows[index]
            cursor = continuation(index + 1)
            used += _size(row) + bool(header[group])
            required = used + _size(cursor)
            if required > max_bytes:
                minimum = min(minimum, required)
                break
            header[group].append(row)
            header["next_page"] = cursor
        if header["next_page"]:
            return header

    group, row = rows[start]
    serialized = canonical(row)
    if offset >= len(serialized):
        raise ValueError("invalid fragment offset; restart with the first page")

    def fragment(stop):
        end = stop == len(serialized)
        part = dict(group=group, id=row["id"], offset=offset, json=serialized[offset:stop], end=end)
        cursor = continuation(start + 1) if end else continuation(start, stop)
        return dict(header, fragment=part, next_page=cursor)

    # Финальный фрагмент также может быть короче за счёт снятого курсора.
    final = fragment(len(serialized))
    if _size(final) <= max_bytes:
        return final
    minimum = min(_size(final) if offset else minimum, _size(fragment(offset + 1)))
    if minimum > max_bytes:
        raise ValueError(f"max_bytes too small: minimum {minimum} UTF-8 bytes for progress; restart with page=first")
    low, high = offset + 1, min(len(serialized) - 1, offset + max_bytes)
    while low < high:
        middle = (low + high + 1) // 2
        if _size(fragment(middle)) <= max_bytes:
            low = middle
        else:
            high = middle - 1
    return fragment(low)
