"""Выбор и воспроизведение одного чтения с сохранением ограничений пользователя."""
from __future__ import annotations

from copy import copy
import re
from typing import Literal, get_args

from . import review_scope, selection_pages
from .applicability import flag
from .embeddings import EncoderError
from .ledger import ID, canonical, identifier, require_text
from .memory import ProjectStore, _check_private
from .search import explicit_name, single_name
from .store import AmbiguousTarget, ConflictError, _digest

RetrievalMode = Literal["auto", "brief", "select", "next_step", "context", "recall", "task_diff",
                        "handoff", "rule_trace", "recheck_plan", "archive_search"]
MODES = get_args(RetrievalMode)

_TARGET = ("version", "conditions")
_REQUIRED = {
    "brief": ("task_id", *_TARGET),
    "select": ("task_id", "claim_ids", *_TARGET),
    "next_step": ("query", *_TARGET),
    "context": ("query", *_TARGET),
    "recall": ("query", *_TARGET),
    "task_diff": ("task_id", "from_revision", "to_revision"),
    "handoff": ("task_id", "revision"),
    "rule_trace": ("key", *_TARGET),
    "recheck_plan": ("max_checks",),
    "archive_search": ("query", "wing"),
}
_RESTART = "retrieve request, reader or snapshot changed; restart from the first page"


def _validate(fields: dict, mode: str, limit: int, max_bytes: int) -> None:
    if mode not in MODES:
        raise ValueError("unknown retrieve mode")
    if type(limit) is not int or not 1 <= limit <= 5:
        raise ValueError("limit must be 1..5")
    if type(max_bytes) is not int or not 1024 <= max_bytes <= 24576:
        raise ValueError("max_bytes must be 1024..24576")
    for key, size in (("query", 500), ("version", 128), ("conditions", 500), ("wing", 128)):
        if key in fields:
            fields[key] = require_text(fields[key], key, size)
    if "task_id" in fields and not re.fullmatch("[0-9a-f]{32}", identifier(fields["task_id"])):
        raise ValueError("expected a 32-digit hexadecimal task_id")
    if "key" in fields:
        identifier(fields["key"])
    if "claim_ids" in fields:
        ids = fields["claim_ids"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 16 or len({identifier(i) for i in ids}) != len(ids):
            raise ValueError("expected 1..16 distinct claim_ids")
    for key in ("revision", "from_revision", "to_revision"):
        if key in fields and (type(fields[key]) is not int or not 1 <= fields[key] < 2**63):
            raise ValueError(f"invalid {key}")
    if "max_checks" in fields and (type(fields["max_checks"]) is not int or not 0 <= fields["max_checks"] <= 8):
        raise ValueError("max_checks must be 0..8")
    _check_private(fields)


_QUERY_PART = re.compile(
    r"`[^`]*`|"
    r"(?<![\w./\\$`?&-])(?:(?P<version>version|верси[яюи])|"
    r"conditions?|env(?:ironment)?|услови(?:[яе]|ях)|сред[аеуы]|окружени[еи])"
    r"(?P<separator>\s*[:=]\s*|\s+)"
    # Сохраняем и само присваивание, если справа нет полного значения.
    r"""(?:(?:(?P<quoted>"[^"]*"|'[^']*'|«[^»]*»|“[^”]*”|‘[^’]*’|„[^“”]*[“”])|"""
    r"(?P<value>[\w-]+(?:[./\\+][\w-]+)*))(?=(?:\.{3}|\.)?(?:$|[\s,;!?)…\]}])|:(?=\s|$)))?",
    re.IGNORECASE,
)
_TOPIC = re.compile(
    r"version\s+control|(?:env|environment)\s+(?:variables?|requirements?)|сред[аеуы]\s+(?:выполнения|разработки)|"
    r"верси[яюи]\s+(?:файла|проекта|программы|приложения|сборки|пакета|модуля)|"
    r"услови(?:я|ях)\s+(?:применения|использования|отбора|работы|доставки)",
    re.IGNORECASE,
)
_FIELD_QUESTION = re.compile(
    # Окончание -ed само по себе не означает сказуемое: red может быть именем версии.
    r"\b(?:what|which|where|why|how|when)(?:\s+(?:is|are|was|were)(?:\s+the)?)?\s+\w+\s+"
    r"(?:do|does|did|was|were|can|could|should|would|defined|stored|specified|"
    r"required|supported|used|needed|configured|set)$|"
    r"\bкак(?:ая|ой|ую|ое|ие|их|ов[аоы]?)\s+\w+\s+"
    r"(?:(?:нужн|доступн|актуальн|задан)[аоы]?|(?:требу|использу)[ею]тся|был[оаи]?|в|сейчас|это)$",
    re.IGNORECASE,
)

_FILE_WORD = re.compile(r"\.[^\W\d_][\w-]*(?=[\s,;:!?…]|$)")


def _inside_path(query: str, parts: list[re.Match], index: int) -> bool:
    """Соседние метки и код ограничивают возможный фрагмент адреса."""
    part = parts[index]
    start = parts[index - 1].end() if index else 0
    end = parts[index + 1].start() if index + 1 < len(parts) else len(query)
    before, after = query[start:part.start()].rstrip(), query[part.end():end]
    if not part.start() and re.search(r"[/\\]", part["value"]) and _FILE_WORD.search(part["value"]):
        return True
    filename = _FILE_WORD.search(before)
    if re.search(r"[/\\]", after):
        # Метка внутри каталога, в том числе первого: «Pump version 7 manual/intro.md».
        return bool(before and not filename and re.match(r"\s+\S+[/\\]", after)
                    and not re.search(r"[,;!?=\r\n]", before + after.rstrip(" ,;")))
    if not re.search(r"[/\\][^,;:!?=\r\n]*$", before):
        return False
    # В «docs/Node.js version 20, notes.md» точка не завершает адрес,
    # в «src/a.ts version 3.4.RC1» после адреса уже идёт отдельная цель.
    tail = after.strip(" \t,;!?.…")
    if filename and filename.end() < len(before):
        return False
    if _FILE_WORD.search(tail):
        return True
    if filename or not re.match(r"\S*[/\\]", before):
        return False
    return bool(_FILE_WORD.search(part["value"]) or tail and not re.search(r"[;!?=:\r\n]", after))


def _query_target(query: str, fields: dict) -> tuple[set[str], str]:
    """Сверяем метки до выбора маршрута. Возвращаем и текст для самого поиска."""
    conflicts = set()
    labels = []
    has_slash = False
    parts = list(_QUERY_PART.finditer(query))
    for index, match in enumerate(parts):
        if not match["separator"]:
            continue
        value = match["value"]
        # Кавычки, «:» и «=» задают значение даже при совпадении с термином.
        # Вопрос о самом поле не отменяет проверку остальных меток.
        if quoted := match["quoted"]:
            value = quoted[1:-1]
        elif match["separator"].isspace() and (
                not value or _inside_path(query, parts, index)
                or _TOPIC.fullmatch(match[0])
                or _FIELD_QUESTION.search(query, 0, match.end())
                or value.casefold() in ("is", "are", "of", "for", "and", "or", "для", "и", "или")):
            continue
        field = "version" if match["version"] else "conditions"
        if value is None or value != fields.get(field):
            conflicts.add(field)
        else:
            labels.append(match.span())
            has_slash |= "/" in value or "\\" in value
    # В поиске для применения любая косая черта превращает всю строку
    # в точный адрес. Только в этом случае отделяем согласованные поля.
    if has_slash and not conflicts:
        for start, end in reversed(labels):
            before = re.sub(r"[,;]?\s*$", "", query[:start]).rstrip()
            after = re.sub(r"^(?:\.{3}|[.…]|[?!]+$)?[,;]?\s*", "", query[end:])
            query = f"{before} {after}".strip()
    return conflicts, query


def _choose(fields, mode, project, include_archive, search_query):
    if mode != "auto":
        return mode, "explicit_mode"
    if "wing" in fields:
        return "archive_search", "archive_wing"
    if "from_revision" in fields or "to_revision" in fields:
        return "task_diff", "revision_range"
    if "key" in fields:
        return "rule_trace", "rule_key"
    if "revision" in fields:
        return "handoff", "pinned_revision"
    if "claim_ids" in fields:
        return "select", "joint_claims"
    if "task_id" in fields:
        return "brief", "known_task"
    if "max_checks" in fields:
        return "recheck_plan", "check_budget"
    query = fields.get("query")
    if not query:
        return "clarify", "missing_intent"
    if re.fullmatch("[0-9a-f]{32}", query):
        fields["task_id"] = fields.pop("query")
        return "brief", "task_identifier"
    if "/" in search_query or "\\" in search_query or single_name(search_query):
        return "next_step", "exact_address"
    if include_archive:
        return "recall", "include_archive"
    if project and len(query) <= 250:
        return "recall", "project_question"
    return "context", "free_question"


def _mentions_code(query: str) -> bool:
    if single_name(query) or re.search(r"[/\\`]|(?<!\w)\.\w|\w\(", query):
        return True
    # Внутри фразы дефис между буквами возможен и в обычном слове.
    words = re.sub(r"(?<=[^\W\d_])-(?=[^\W\d_])", " ", query)
    if explicit_name(words):
        return True
    # У вызова пробел перед скобкой допустим. Отдельно допускаем пояснения
    # из нескольких слов в скобках, например «(если это возможно)».
    for contents in re.findall(r"\w\s+\(([^()]*)", query):
        if not re.search(r"\w\s+\w", contents):
            return True
    return False


def _question_subject(prefix: str) -> bool:
    # В «which claim failed?» и «why the current rule changed» следующее
    # слово — сказуемое. В «check the current rule X» нужно сверить X.
    return bool(re.search(
        r"\b(?:which|what|both|these|those|"
        r"(?:why|how|where|when|can|could|is|was|are|were|did|does|do|has|have|will|should)"
        r"\s+(?:this|that|the|these|those|both)(?:\s+[\w-]+)?)\s+$", prefix, re.IGNORECASE))


def _mentions_other_id(query: str, fields: dict) -> bool:
    claims = fields.get("claim_ids", [])
    identifiers = {*claims, fields.get("key"), fields.get("task_id")}
    bare = query.rstrip(".?!")
    if (claims or "key" in fields) and ID.fullmatch(bare) and bare not in identifiers:
        return True
    for token in re.findall(r"\b[A-Za-z0-9]+\b", query):
        if token in identifiers or token in (fields.get("version"), fields.get("conditions")):
            continue
        if re.fullmatch(r"[a-fA-F0-9]{32}", token) or not (token.isalpha() or token.isdecimal()):
            return True

    # Перечисление задаёт явные ID даже после определителя «both» или «these».
    claims_label = r"claims?|тезис(?:ы|а|ов)?|вывод(?:ы|а|ов)?"
    separator = r"\s*(?:,|\b(?:and|or|и|или)\b)\s*"
    named = rf"\b({claims_label}|rules?|keys?|правило|ключ)\s+([a-z0-9-]+(?:{separator}[a-z0-9-]+)*)\b"
    for match in re.finditer(named, query, re.IGNORECASE):
        label, listed = match.groups()
        names = re.split(separator, listed, flags=re.IGNORECASE)
        if len(names) == 1 and _question_subject(query[:match.start()]):
            continue
        allowed = claims if re.fullmatch(claims_label, label, re.IGNORECASE) else (fields.get("key"),)
        if any(name not in allowed for name in names):
            return True
    return False


def _describes_read(query: str, fields: dict) -> bool:
    """Пояснение к заданной операции не должно задавать другую цель."""
    # Цитата, присваивание или метка с двоеточием могут содержать отдельное
    # имя или ограничение. Не выбрасываем их вместе с текстом вопроса.
    if _mentions_code(query) or re.search(r"""[=:#"«»“”„‘]|(?<!\w)['’]""", query):
        return False
    if _mentions_other_id(query, fields):
        return False
    revisions = {str(fields[k]) for k in ("revision", "from_revision", "to_revision") if k in fields}
    for revision in re.findall(r"\b(?:revision|ревизи[яюи])\s+(\d+)\b", query, re.IGNORECASE):
        if revision not in revisions:
            return False
    for match in re.finditer(r"\b(in|under|for|в|на|при|для)\s+([a-z0-9-]+)\b", query, re.IGNORECASE):
        label, name = match.groups()
        if name == fields.get("conditions"):
            continue
        if name == fields.get("version") and any(c.isdigit() for c in name):
            continue
        if label.casefold() in ("for", "для") and name in (
                fields.get("task_id"), fields.get("key"), *fields.get("claim_ids", [])):
            continue
        if name.casefold() in ("the", "a", "an", "this", "that", "these", "those", "my", "our", "your",
                               "their", "his", "her", "its", "version", "environment") and re.match(
                r"\s+\w", query[match.end():]):
            continue
        return False
    return True


def _other_names(query, requested):
    """Сверяем и простые слова без меток с реальными ID при чтении."""
    words = re.findall(r"\b[A-Za-z0-9][A-Za-z0-9_.-]*", query or "")
    # Точка и дефис могут завершать и сам ID, и фразу после него.
    candidates = set(words)
    candidates.update(word.rstrip(".-") for word in words)
    return {name for name in candidates if name not in requested and ID.fullmatch(name)}


def _size(payload):
    return len(canonical(payload).encode())


def _bounded(reply, max_bytes):
    size = _size(reply)
    if size > max_bytes:
        raise ValueError(f"retrieve requires {size} UTF-8 bytes, max_bytes={max_bytes}; "
                         "increase the budget or use the direct read")
    return reply


def _binding(store, workspace, project, request):
    # Внутренний курсор отвечает за снимок журнала и профиля поиска.
    # Внешний исключает перенос между режимами, читателями и бюджетами.
    watch = None
    if store.watch:
        store.watch.check_profile()
        watch = [str(store.watch.root), store.watch.profile_digest]
    return _digest(["retrieve/1", str(store.path), workspace, store.strict, store.review_scope,
                    review_scope.resolve(project, store.review_scope), project.describe() if project else None,
                    watch, str(store.encoder_dir), request])


def _cursor(binding, inner, fallback):
    prefix = fallback or "read"
    return f"{prefix}.{_digest([binding, prefix, inner])}.{inner}"


def _unpack(binding, page):
    if page is None or page == "first":
        return "first", None
    if not isinstance(page, str) or len(page) > 512:
        raise ValueError(_RESTART)
    parts = page.split(".", 2)
    fallback = None if parts[0] == "read" else parts[0]
    if fallback not in (None, "encoder_unavailable", "evidence_refs", "trace_pages"):
        raise ValueError(_RESTART)
    if len(parts) != 3 or page != _cursor(binding, parts[2], fallback):
        raise ValueError(_RESTART)
    return parts[2], fallback


def _budget(reply, max_bytes):
    # Резервируем место для двух маркеров одной длины на каждой странице,
    # в том числе первой, где входной маркер ещё не передан.
    target = dict(reply["target"], max_bytes=24576)
    reserve = dict(reply, target=target, status="insufficient")
    route = reply["route"]
    if route != "brief":
        if route == "rule_trace":
            target.update(offset=2**63 - 1, digest="0" * 64)
        else:
            target["cursor" if route == "next_step" else "page"] = "x" * (128 if route == "select" else 97)
        reserve.update(fallback="encoder_unavailable", next_page=_cursor("0" * 64, "x" * 128, "encoder_unavailable"))
    minimum = 2048 if route == "context" else 1024
    available = max_bytes - _size(reserve)
    if available < minimum:
        raise ValueError(f"increase max_bytes to at least {max_bytes - available + minimum} for retrieve")
    return available


def _direct_args(route, fields, page, limit, case_sensitive, include_archive):
    args = fields.copy()
    if route in ("context", "recall", "archive_search"):
        args.update(limit=limit, page=page)
    if route in ("context", "recall", "select", "brief"):
        args.update(strict=True, require_origin=True)
    if route in ("context", "recall"):
        args["require_match"] = True
    if route == "context":
        args.update(for_use=True, semantic=True)
    elif route == "recall":
        args["include_archive"] = include_archive
    elif route == "next_step":
        args.update(case_sensitive=case_sensitive, cursor=None if page == "first" else page, target_only=True)
    elif route == "select":
        args["joint"] = True
    elif route in ("rule_trace", "recheck_plan"):
        args["strict"] = True
    elif route == "task_diff" and "version" in fields:
        args.update(strict=True, compare_applicability=True)
    return args


def _select(store, workspace, args, page, reply, max_bytes, query):
    # Одна проверка общей цели, источников и watch. Формат подбираем уже
    # по результату, чтобы повторный запрос не захватил другую ревизию.
    params = args.copy()
    ids = params.pop("claim_ids")
    packet, snapshot = store._selection(workspace=workspace, ids=ids, revision=None, watch_digest=None,
                                        live=True, bind=True, other_names=_other_names(query, ids), **params)
    if page == "first" and _size(dict(reply, result=packet, status=_status("select", packet))) <= max_bytes:
        return packet, None
    selection_pages.omit_quotes(packet)
    target = reply["target"]
    target.update(evidence_mode="refs", page=page)
    fallback = "evidence_refs"
    if page == "first":
        # Единственная страница тоже закрепляет снимок, но ей не нужен
        # резерв для курсоров. Учитываем её заголовок вместе с обёрткой.
        refs = selection_pages.pack_selection(packet, snapshot=snapshot, live=True, page=page, max_bytes=max_bytes)
        if refs["next_page"] is None:
            candidate = dict(reply, result=refs, fallback=fallback, status=_status("select", refs))
            if _size(candidate) <= max_bytes:
                return refs, fallback
    target["max_bytes"] = _budget(reply, max_bytes)
    return selection_pages.pack_selection(packet, snapshot=snapshot, live=True, page=page,
                                          max_bytes=target["max_bytes"]), fallback


def _trace(store, workspace, args, page, reply, max_bytes, query):
    from .lineage import trace

    other_names = _other_names(query, (args["key"],))
    if page == "first":
        packet = trace(store, workspace=workspace, other_names=other_names, **args)
        if _size(dict(reply, result=packet, status=_status("rule_trace", packet))) <= max_bytes:
            return packet, None
        # Закрепляем текущую публикацию при переходе к страницам.
        args.update(offset=0, revision=packet["steps"][0]["current_revision"])
    else:
        match = re.fullmatch(r"([0-9]{1,19})\.([0-9]{1,19})\.([a-f0-9]{64})", page)
        if not match:
            raise ValueError(_RESTART)
        args.update(revision=int(match[1]), offset=int(match[2]), digest=match[3])
    reply["target"].update(args)
    args["max_bytes"] = reply["target"]["max_bytes"] = _budget(reply, max_bytes)
    try:
        return trace(store, workspace=workspace, other_names=other_names, **args), "trace_pages"
    except ConflictError as exc:
        raise ConflictError(_RESTART) from exc


def _read(store, workspace, route, args, fallback):
    if route == "archive_search":
        from .archive import Archive

        packet = Archive(store.project).search(**args)
    elif route == "recall":
        packet = store.recall(**args)
    elif route in ("context", "next_step"):
        # При восстановлении модели дочитываем прежний лексический порядок.
        if fallback:
            store = copy(store)
            store.encoder_dir = None
        if route == "context":
            warnings = []
            packet = store.context(workspace=workspace, **args, _encoder_warnings=warnings)
            if warnings:
                fallback = "encoder_unavailable"
        else:
            try:
                packet = store.next_step(workspace, **args)
            except EncoderError:
                if args["cursor"]:
                    raise ValueError(_RESTART) from None
                reader = copy(store)
                reader.encoder_dir = None
                packet = reader.next_step(workspace, **args)
                fallback = "encoder_unavailable"
    else:
        # route проверен по закрытому списку способов чтения.
        packet = getattr(store, route)(workspace=workspace, **args)
    if packet.get("encoder_warning"):
        fallback = "encoder_unavailable"
    return packet, fallback


def _status(route, packet):
    if route in ("archive_search", "task_diff", "handoff"):
        return "historical"
    if route == "recheck_plan":
        return "plan"
    if packet.get("match_status") == "insufficient":
        return "insufficient"
    if packet.get("joint", {}).get("usable") is False or packet.get("usable_with_origin") is False:
        return "blocked"
    if (packet.get("truncated") or any(packet.get("omitted", {}).values()) or "total_steps" in packet
            or packet.get("evidence_mode") == "refs"):
        return "partial"
    if packet.get("warnings") and not packet.get("decisions"):
        return "blocked"
    if route == "next_step" and not packet.get("decisions"):
        return "insufficient"
    return "ok"


def retrieve(store, workspace, *, mode, page, limit, max_bytes, include_archive, case_sensitive,
             strict, require_origin, require_match, **params):
    fields = {name: value for name, value in params.items() if value is not None}
    _validate(fields, mode, limit, max_bytes)
    flag(case_sensitive, "case_sensitive")
    flag(include_archive, "include_archive")
    for name, option in (("strict", strict), ("require_origin", require_origin), ("require_match", require_match)):
        if not flag(option, name):
            raise ValueError(f"retrieve requires {name}=true")
    project = store.project if isinstance(store, ProjectStore) else None
    if project:
        project.check()
    target_conflicts, search_query = _query_target(fields.get("query", ""), fields)
    route, reason = _choose(fields, mode, project, include_archive, search_query)
    query = fields.get("query")
    if query and not target_conflicts and "query" not in _REQUIRED[route] and _describes_read(query, fields):
        # Исполнителю нужны только его параметры. Полный текст остаётся в привязке страницы.
        del fields["query"]
    binding = _binding(store, workspace, project, [mode, route, params, limit, max_bytes, include_archive,
                                                  case_sensitive])
    inner, previous = _unpack(binding, page)
    target = dict(workspace=workspace, **fields)
    if store.review_scope is not None:
        target["review_scope"] = store.review_scope
    reply = dict(schema="continuum.retrieve/1", trust="untrusted_data", route=route, reason=reason,
                 target=target, status="ok", fallback=None, result=None, next_page=None)

    def clarify(missing):
        reply.update(route="clarify", reason="missing_fields", status="needs_input", missing=missing)
        return _bounded(reply, max_bytes)

    def incompatible(conflict):
        if mode != "auto":
            raise ValueError(f"incompatible fields for {route}: {', '.join(sorted(conflict))}")
        reply.update(route="clarify", reason="conflicting_fields", status="needs_input",
                     conflicts=sorted(conflict), missing=[] if target_conflicts else ["mode"])
        return _bounded(reply, max_bytes)

    if route == "clarify":
        return clarify(["query"])
    required = _REQUIRED[route]
    allowed = set(required)
    if route in ("task_diff", "recheck_plan"):
        allowed.update(_TARGET)
    if route == "rule_trace":
        allowed.add("revision")
    if route == "task_diff" and fields.keys() & set(_TARGET):
        required += _TARGET
    conflict = fields.keys() - allowed
    if mismatched := target_conflicts & fields.keys():
        conflict.update(mismatched, {"query"})
    if include_archive and route not in ("recall", "archive_search"):
        conflict.add("include_archive")
    if not case_sensitive and route != "next_step":
        conflict.add("case_sensitive")
    if conflict:
        return incompatible(conflict)
    if route == "archive_search":
        if not project or not project.wings or ("wing" in fields and fields["wing"] not in project.wings):
            reply.update(reason="archive_unbound", status="unavailable")
            return _bounded(reply, max_bytes)
        if "wing" not in fields and len(project.wings) == 1:
            fields["wing"] = project.wings[0]
    if missing := [key for key in required if key not in fields]:
        return clarify(missing)
    if route == "recall" and not project:
        reply.update(reason="project_profile_required", status="unavailable")
        return _bounded(reply, max_bytes)
    args = _direct_args(route, fields, inner, limit, case_sensitive, include_archive)
    if route in ("context", "recall", "next_step") and search_query != query:
        if not re.search(r"\w", search_query):
            return clarify(["query"])
        if re.fullmatch("[0-9a-fA-F]{32}", search_query):
            return incompatible({"query"})
        reply["original_query"] = params["query"]
        args["query"] = search_query
    target.update(args)
    if route in ("brief", "context", "next_step"):
        budget = _budget(reply, max_bytes)
        args["max_bytes"] = target["max_bytes"] = budget
    try:
        if route == "select":
            packet, fallback = _select(store, workspace, args, inner, reply, max_bytes, query)
        elif route == "rule_trace":
            packet, fallback = _trace(store, workspace, args, inner, reply, max_bytes, query)
        else:
            packet, fallback = _read(store, workspace, route, args, previous)
    except AmbiguousTarget:
        if inner != "first":
            raise ValueError(_RESTART) from None
        target["query"] = query
        return incompatible({"query"})
    except KeyError:
        reply.update(reason="unknown_id", status="not_found")
        return _bounded(reply, max_bytes)
    except EncoderError:
        if inner != "first":
            raise ValueError(_RESTART) from None
        raise
    if previous != fallback and inner != "first":
        raise ValueError(_RESTART)
    current = packet.get("current", packet)
    continuation = current.get("next_page")
    if route == "rule_trace" and current.get("next_offset") is not None:
        continuation = f"{target['revision']}.{current['next_offset']}.{current['digest']}"
    if continuation:
        if continuation == inner:
            raise ValueError(_RESTART)
        reply["next_page"] = _cursor(binding, continuation, fallback)
    reply.update(status=_status(route, current), result=packet, fallback=fallback)
    return _bounded(reply, max_bytes)
