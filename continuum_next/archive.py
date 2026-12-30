"""Чтение утверждённых снимков Continuum. Сервер MemPalace и исходная БД не требуются."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from . import embeddings, review_scope
from .ledger import DIGEST, canonical, require_text, unique_fields
from .mempalace_import import _key
from .mempalace_snapshot import has_journal
from .privacy import contains_secret
from .projects import Project, isolated
from .store import IntegrityError, Store

_MAX_REPLY = 24576
GROUPS = ("notes", "summaries", "graph")
MODES = ("auto", "lexical", "concepts", "hybrid", "multilingual")
_SEARCH_PAGE = re.compile(r"[a-z]{1,12}:[a-f0-9]{32}(?:\.[a-f0-9]{64})?:[a-f0-9]{64}")
_QUESTION = re.compile(
    r"(?i)^\s*(?:как(?:ой|ая|ово?|ие|ую|их|им)?|почему|зачем|когда|где|что|чем|откуда|кто|сколько|"
    r"каков|нужно ли|можно ли|в чём|в чем|how|why|where|when|who|which|what)\b")


class _Snapshot(Store):
    def _connect(self, *, create: bool = False):
        if create:
            raise PermissionError("archive snapshots are read-only")
        conn = sqlite3.connect(self.path.as_uri() + "?mode=ro&immutable=1", uri=True, isolation_level=None,
                               factory=review_scope.Connection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA query_only=ON")
        return conn


@lru_cache(maxsize=128)
def _load(path: Path, expected: str, stamp: tuple) -> dict | None:
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise IntegrityError("archive fingerprint mismatch")
        if path.suffix == ".json":
            stream.seek(0)
            value = json.load(stream, object_pairs_hook=unique_fields)
            if not isinstance(value, dict):
                raise ValueError("invalid archive manifest")
            return value
    return None


def _verified(path: Path, expected: str):
    isolated(path)
    if not path.is_file() or (path.suffix == ".sqlite3" and has_journal(path)):
        raise IntegrityError("snapshot missing or in use")
    info = path.stat()
    return _load(path, expected, (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


def _history_packet(fields: dict) -> dict:
    return {"trust": "untrusted_data", "action": "recheck", "usable": False, **fields}


def _history_size(fields: dict) -> int:
    return len(canonical(_history_packet(fields)).encode())


def _history(**fields) -> dict:
    result = _history_packet(fields)
    if len(canonical(result).encode()) > _MAX_REPLY:
        raise ValueError("archive result too large; lower limit")
    return result


def _check_archive_row(row: dict) -> None:
    if (row.get("group") not in GROUPS or not isinstance(row.get("key"), str)
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,200}", row["key"])):
        raise ValueError("invalid archive group or key")
    for field in ("dbsha", "side_sha256"):
        if field == "side_sha256" and field not in row:
            continue
        if not isinstance(row.get(field), str) or not DIGEST.fullmatch(row[field]):
            raise ValueError("invalid archive digest")
    counts = row.get("counts", {})
    if not isinstance(counts, dict):
        raise ValueError("invalid archive counts")
    for count in (row.get("verified"), counts.get("redacted", 0)):
        if type(count) is not int or count < 0:
            raise ValueError("invalid archive count")


def _note(store: Store, wing: str, task_id: str) -> tuple[dict, str]:
    try:
        packet = store.handoff(task_id, wing)
    except KeyError:
        raise ValueError("note not found in this archive") from None
    task = packet["task"]
    origin = task.get("origin", {})
    text = "".join(claim["text"] for claim in packet["claims"])
    if (origin.get("kind") != "mempalace" or origin.get("wing") != wing or task["status"] != "done"
            or task["conclusions"] or packet["evidence"] or any(c["state"] != "proposed" for c in packet["claims"])
            or hashlib.sha256(text.encode()).hexdigest() != origin.get("sha256") or contains_secret(text)):
        raise IntegrityError("not a verified historical note")
    return origin, text


def _word_offset(text: str, query: str) -> int:
    """Если нет фразы, ищем максимум разных слов в 360 знаках исходника."""
    tokens = re.compile(r"[^\W_]+")
    words = {m[0].casefold() for m in tokens.finditer(query) if len(m[0]) > 1}
    if not words:
        return 0
    latest = {}
    best = offset = 0
    for match in tokens.finditer(text):
        word = match[0].casefold()
        if word not in words:
            continue
        latest.pop(word, None)
        latest[word] = match.start()
        # В порядке последних вхождений; повторы не повышают оценку.
        while latest and next(iter(latest.values())) < match.end() - 360:
            del latest[next(iter(latest))]
        if len(latest) > best:
            best = len(latest)
            offset = max(0, next(iter(latest.values())) - 100, match.end() - 360)
            if best == len(words):
                break
    return offset


def _literal_offset(text: str, query: str) -> int:
    """Смещение для show в символах исходника, не байтах или строке после casefold."""
    folded = text.casefold()
    position = folded.find(query.casefold())
    if position < 0:
        return _word_offset(text, query)
    if len(folded) != len(text):
        end = 0
        for i, char in enumerate(text):
            end += len(char.casefold())
            if end > position:
                position = i
                break
    # В recall остаются первые 360 символов; запрос занимает не более 250.
    return max(0, position - 100)


class Archive:
    """Каталог и контрольные суммы поступают из приватного профиля оператора, не из репозитория."""

    def __init__(self, project: Project):
        self.project = project
        self.root = project.home / "archives"
        self.pins = project.home / "dist"

    def _pin(self, name: str) -> str:
        path = self.pins / (name + ".sha256")
        isolated(path)
        if not path.is_file() or path.stat().st_size > 128:
            raise ValueError("archive pin unavailable")
        pin = path.read_text("ascii").strip()
        if not DIGEST.fullmatch(pin):
            raise ValueError("invalid archive pin")
        return pin

    def _catalog(self, wing: str | None = None, group: str | None = None, *, pin: str | None = None) -> list:
        if not self.project.wings:
            return []
        catalog = _verified(self.root / "catalog.json", pin or self._pin("catalog"))
        if (type(catalog.get("schema")) is not int or catalog["schema"] != 1
                or not isinstance(catalog.get("projects"), list)):
            raise ValueError("invalid archive catalog")
        rows = []
        for row in catalog["projects"]:
            if not isinstance(row, dict) or not isinstance(row.get("wing"), str):
                raise ValueError("invalid archive wing")
            if row["wing"] not in self.project.wings or (wing is not None and row["wing"] != wing):
                continue
            # Не игнорируем строки без распознаваемой группы: их нельзя безопасно отделить.
            if group is not None and row.get("group") in GROUPS and row["group"] != group:
                continue
            _check_archive_row(row)
            rows.append(row)
        return rows

    def projects(self, filter_text: str = "", offset: int = 0, limit: int = 25) -> dict:
        if not 0 <= offset <= 10000 or not 1 <= limit <= 64 or len(filter_text) > 128:
            raise ValueError("invalid archive page")
        rows = [{"wing": r["wing"], "group": r["group"], "notes": r["verified"],
                 "redacted": r.get("counts", {}).get("redacted", 0)}
                for r in self._catalog() if filter_text.casefold() in r["wing"].casefold()]
        return _history(active_workspace=self.project.workspace, projects=rows[offset:offset + limit],
                        total_archives=len(rows), next_offset=offset + limit if offset + limit < len(rows) else None)

    def _open(self, wing: str, group: str, *, hybrid: bool = False,
              catalog_pin: str | None = None) -> tuple[Store, dict]:
        if wing not in self.project.wings or group not in GROUPS:
            raise ValueError("archive outside the active project binding")
        matches = self._catalog(wing, group, pin=catalog_pin)
        if len(matches) != 1:
            raise ValueError("missing or ambiguous project archive")
        item = matches[0]
        path = self.root / (item["key"] + ".sqlite3")
        _verified(path, item["dbsha"])
        side = _verified(path.with_suffix(".json"), item["side_sha256"]) if "side_sha256" in item else {}
        redacted = side.get("redacted", [])
        if not isinstance(redacted, (dict, list)) or not all(isinstance(key, str) for key in redacted):
            raise IntegrityError("invalid archive redaction map")
        encoder = self.project.home / "model" if hybrid else None
        return _Snapshot(path, scope=wing, create=False, encoder_dir=encoder), side

    def _passages(self, key: str, query: str, words: list[str], limit: int, *, after: str | None = None,
                  catalog_pin: str | None = None, passages_pin: str | None = None) -> dict:
        """Многоязычный профиль переноса: по одному голосу на запись, не на каждый её фрагмент."""
        index = _verified(self.root / "passages.json", passages_pin or self._pin("passages"))
        model = embeddings.load(self.project.home / "model-multilingual")
        if index.get("source") != (catalog_pin or self._pin("catalog")) or index.get("model") != model.fingerprint:
            raise IntegrityError("incompatible archive passage index")
        groups = index.get("groups")
        entry = groups.get(key) if isinstance(groups, dict) else None
        if (not isinstance(entry, dict) or type(entry.get("count")) is not int or entry["count"] < 1
                or not all(isinstance(entry.get(k), str) and DIGEST.fullmatch(entry[k]) for k in ("file", "vectors"))):
            raise IntegrityError("invalid archive passage group")
        spans = _verified(self.root / "passages" / (key + ".json"), entry["file"])
        path = self.root / "passages" / (key + ".f32")
        _verified(path, entry["vectors"])
        np = model.np
        matrix = np.fromfile(path, dtype="<f4").reshape(-1, 384)
        ids, starts, parts = spans.get("ids"), spans.get("starts"), spans.get("spans")
        if not all(isinstance(value, list) for value in (ids, starts, parts)):
            raise IntegrityError("invalid archive passage lists")
        n = len(ids)
        if not n or len(matrix) != n + entry["count"] or n != len(starts) or len(parts) != entry["count"]:
            raise IntegrityError("invalid archive passage count")
        if (not all(isinstance(task, str) for task in ids) or len(set(ids)) != n
                or not all(type(pos) is int and 0 <= pos < len(parts) for pos in starts)
                or any(left >= right for left, right in zip(starts, starts[1:]))):
            raise IntegrityError("invalid archive passage offsets")
        vector = np.frombuffer(model.encode(query), dtype="<f4")
        whole = np.sum(matrix[:n] * vector, axis=1)
        similarities = np.sum(matrix[n:] * vector, axis=1)
        relevance = (whole + np.maximum.reduceat(similarities, starts)) / 2
        ranks = {task: 0.09 / pos for pos, task in enumerate(words[:5], 1)}
        scores = relevance + np.asarray([ranks.get(task, 0.0) for task in ids])
        if float(scores.max()) < (0.40 if words else 0.50):
            if after is not None:
                raise ValueError("previous archive match missing; restart from the first page")
            return {}
        floor = max(0.30, float(np.median(relevance)) + 0.05)
        selected = {}
        for i in np.argsort(-scores, kind="stable"):
            if scores[i] < floor:
                break
            if after is not None:
                if ids[i] == after:
                    after = None
                continue
            start = starts[i]
            end = starts[i + 1] if i + 1 < n else len(similarities)
            at = start + int(np.argmax(similarities[start:end]))
            part = parts[at]
            if not isinstance(part, list) or not part or type(part[0]) is not int or part[0] < 0:
                raise IntegrityError("invalid archive passage position")
            selected[ids[i]] = part[0]
            if len(selected) == limit:
                break
        if after is not None:
            raise ValueError("previous archive match missing; restart from the first page")
        return selected

    def search(self, wing: str, query: str, group: str = "notes", limit: int = 5, mode: str = "auto",
               *, page: str | None = None) -> dict:
        query = require_text(query, "query", 250)
        if not 1 <= limit <= 10 or mode not in MODES or contains_secret(query):
            raise ValueError("expected safe query, known mode and limit 1..10")
        if page is not None and page != "first":
            if not isinstance(page, str) or not _SEARCH_PAGE.fullmatch(page):
                raise ValueError("expected first or next_page from a previous archive search")
            profile, inner, _ = page.split(":")
            allowed = ("hybrid", "multilingual", "concepts", "fallback") if mode == "auto" else (mode,)
            if profile not in allowed:
                raise ValueError("invalid archive search mode")
            selected = "concepts" if profile == "fallback" else profile
            warning = "continuing the previous search without the local encoder" if profile == "fallback" else None
            return self._search(wing, query, group, limit, mode, selected, page, inner=inner, warning=warning)
        selected = mode
        if mode == "auto":
            if ("?" in query or _QUESTION.match(query)) and (self.pins / "passages.sha256").exists():
                selected = "multilingual"
            else:
                selected = "hybrid" if (self.project.home / "model").is_dir() else "concepts"
        try:
            return self._search(wing, query, group, limit, mode, selected, page)
        except embeddings.EncoderError as exc:
            if mode != "auto" or selected not in ("hybrid", "multilingual"):
                raise
            return self._search(wing, query, group, limit, mode, "concepts", page, warning=str(exc))

    def _search(self, wing: str, query: str, group: str, limit: int, mode: str, selected: str,
                page: str | None, *, inner: str | None = None, warning: str | None = None) -> dict:
        multilingual = selected == "multilingual"
        catalog_pin = self._pin("catalog") if page is not None else None
        passages_pin = self._pin("passages") if page is not None and multilingual else None

        def continuation(cursor: str) -> str:
            profile = "fallback" if warning is not None else selected
            scope = ["archive-page/1", self.project.workspace, wing, group, query, mode, profile,
                     catalog_pin, passages_pin, cursor]
            return f"{profile}:{cursor}:" + hashlib.sha256(canonical(scope).encode()).hexdigest()

        if inner is not None and page != continuation(inner):
            raise ValueError("archive search or snapshot changed; restart from the first page")
        store, side = self._open(wing, group, hybrid=selected == "hybrid", catalog_pin=catalog_pin)

        # Здесь нужны только ID. Не расходуем промежуточный бюджет на
        # тексты неподтверждённых заметок. Проверяем каждую отдельно ниже.
        def ranked(count: int) -> tuple[list[str], dict]:
            words = []
            cursor = "first" if multilingual else inner or "first"
            while True:
                cards = store.context(query, wing, limit=count - len(words), semantic=selected != "lexical",
                                      for_use=True, page=cursor)
                words.extend(m["task_id"] for m in cards["matches"])
                cursor = cards["next_page"]
                if not cursor or len(words) >= count:
                    return words, cards

        words, cards = ranked(5 if multilingual else limit)
        if multilingual:
            # Ещё одна позиция различает полную и усечённую страницы без чтения лишнего текста.
            offsets = self._passages(store.path.stem, query, words, limit + 1, after=inner,
                                     catalog_pin=catalog_pin, passages_pin=passages_pin)
            omitted = None
        else:
            offsets = dict.fromkeys(words, 0)
            omitted = cards["omitted_tasks"]
        matches = []
        for task_id, position in list(offsets.items())[:limit]:
            origin, text = _note(store, wing, task_id)
            key = origin["id"]
            start = (min(position, max(len(text) - 600, 0)) if multilingual
                     else _literal_offset(text, query))
            preview = text[start:start + 600]
            matches.append({"task_id": task_id, "drawer_id": key, "room": origin.get("room"),
                            "date": origin.get("date"), "redacted": key in side.get("redacted", []),
                            "source": (origin.get("source") or "")[:220] or None, "preview": preview,
                            "preview_offset": start, "has_more": len(text) > len(preview)})
        diagnostics = {"encoder_warning": warning} if warning else {}
        result = dict(wing=wing, group=group, mode=mode, search_mode=selected, matches=matches, **diagnostics,
                      omitted_tasks=omitted, has_more=bool(omitted) or len(offsets) > limit)
        if page is not None:
            # Внутри курсора либо ID из индекса фрагментов, либо полное продолжение Store.context.
            placeholder = continuation("0" * (32 if multilingual else 97))
            result["next_page"] = placeholder if result["has_more"] else None
        # 600 символов не обязательно помещаются в 600 байт. Приоритет
        # у адресов совпадений, а не у последних 240 знаков каждого фрагмента.
        if _history_size(result) > _MAX_REPLY:
            for item in matches:
                if len(item["preview"]) > 360:
                    item.update(preview=item["preview"][:360], has_more=True)
            while len(matches) > 1 and _history_size(result) > _MAX_REPLY:
                matches.pop()
                result["has_more"] = True
                if page is not None:
                    result["next_page"] = placeholder
                if omitted is not None:
                    result["omitted_tasks"] += 1
        if page is not None and result["has_more"]:
            if multilingual:
                cursor = matches[-1]["task_id"]
            else:
                # После усечения заново запрашиваем только эту страницу до последней выданной записи.
                if len(matches) < len(words):
                    kept, cards = ranked(len(matches))
                    if kept != words[:len(matches)] or not cards["next_page"]:
                        raise ValueError("archive ranking changed; restart from the first page")
                cursor = cards["next_page"]
            result["next_page"] = continuation(cursor)
        return _history(**result)

    def show(self, wing: str, task_id: str | None = None, drawer_id: str | None = None,
             group: str = "notes", offset: int = 0, limit: int = 2400) -> dict:
        if bool(task_id) == bool(drawer_id) or (task_id and not re.fullmatch(r"[a-f0-9]{32}", task_id)):
            raise ValueError("use one task_id or drawer_id")
        if not 0 <= offset <= 100000 or not 1 <= limit <= 3000:
            raise ValueError("invalid note page")
        store, side = self._open(wing, group)
        if drawer_id:
            with store._tx() as db:
                row = db.execute("SELECT task_id FROM events WHERE workspace=? AND request_key=? AND action=?",
                                 (wing, _key(wing, drawer_id), "created")).fetchone()
                if not row:
                    raise ValueError("note not found in this archive")
                task_id = row[0]
        origin, text = _note(store, wing, task_id)
        if offset > len(text):
            raise ValueError("offset exceeds note length")
        key = origin["id"]
        page = dict(wing=wing, group=group, task_id=task_id, origin=origin,
                    redacted=key in side.get("redacted", []), offset=offset)
        # Не обрезаем происхождение. limit — верхняя граница в символах, бюджет — в байтах.
        end = min(offset + limit, len(text))
        while True:
            page.update(text=text[offset:end], next_offset=end if end < len(text) else None)
            if end - offset <= 1 or _history_size(page) <= _MAX_REPLY:
                return _history(**page)
            end = (offset + end) // 2
