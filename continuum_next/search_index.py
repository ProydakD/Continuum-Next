"""Перестраиваемый индекс. Изменения выполняются в транзакции вызывающего Store."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from functools import lru_cache
from hashlib import sha256
from heapq import nlargest
from pathlib import Path

from . import rules
from .context import SnapshotKey, _match, assemble
from .freshness import IDENTITY, UNUSABLE
from .ledger import CORRECTION_PREFIX, REPLACEMENT_PREFIX, canonical
from .retrieval_ranking import address_hint_rank
from .search import Query, document, explicit_name, source_token

Read = Callable[[str], dict]
_TRACKED = ("events", "search_snapshots", "search_terms")
_TRIGGERS = {f"search_v1_{table}_{op}": (table, op)
             for table in _TRACKED for op in ("insert", "update", "delete")}
_OBJECTS = (*_TRIGGERS, "search_dirty", "search_snapshots", "search_terms", "search_by_task",
            "search_v10_writer")
_COMPLETE = ":complete:v10"  # Целые JS-имена, включая Unicode, приватные методы и вызовы без владельца.


def installed(conn: sqlite3.Connection) -> bool:
    placeholders = ",".join("?" for _ in _OBJECTS)
    count = conn.execute(f"SELECT COUNT(*) FROM sqlite_master WHERE name IN ({placeholders})", _OBJECTS)
    return count.fetchone()[0] == len(_OBJECTS)


def ensure_schema(conn: sqlite3.Connection) -> None:
    if installed(conn):
        return
    conn.execute("""CREATE TABLE IF NOT EXISTS search_dirty (
        workspace TEXT NOT NULL, task_id TEXT NOT NULL,
        PRIMARY KEY(workspace, task_id)) WITHOUT ROWID""")
    conn.execute("""CREATE TABLE IF NOT EXISTS search_snapshots (
        workspace TEXT NOT NULL, task_id TEXT NOT NULL,
        version TEXT, retired INTEGER NOT NULL, updated_seq INTEGER NOT NULL,
        checksum TEXT NOT NULL, packet TEXT NOT NULL,
        PRIMARY KEY(workspace, task_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS search_terms (
        workspace TEXT NOT NULL, token TEXT NOT NULL, task_id TEXT NOT NULL,
        in_title INTEGER NOT NULL,
        PRIMARY KEY(workspace, token, task_id)) WITHOUT ROWID""")
    conn.execute("CREATE INDEX IF NOT EXISTS search_by_task ON search_terms(workspace, task_id, in_title)")
    # В том числе при записи из клиента 1.0, удалении строк кэша и порче событий.
    # Только после обновления ОБЕИХ проекций в той же транзакции убираем отметку.
    for name, (table, op) in _TRIGGERS.items():
        sides = {"insert": ("NEW",), "update": ("OLD", "NEW"), "delete": ("OLD",)}[op]
        mark = "".join(f"INSERT INTO search_dirty VALUES({s}.workspace,{s}.task_id) "
                       "ON CONFLICT DO NOTHING;" for s in sides)
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS {name} AFTER {op} ON {table} BEGIN {mark} END")
    # Старые клиенты снимают обычную отметку задачи после записи своих термов.
    # Снять вторую отметку может только запись этой задачи в v10.
    conn.execute("""CREATE TRIGGER IF NOT EXISTS search_v10_writer AFTER INSERT ON search_snapshots
        WHEN EXISTS (SELECT 1 FROM search_dirty WHERE workspace=NEW.workspace AND task_id=':complete:v10')
        BEGIN
            INSERT INTO search_dirty VALUES(NEW.workspace, ':v10:' || NEW.task_id) ON CONFLICT DO NOTHING;
        END""")
    conn.execute("INSERT OR IGNORE INTO search_dirty SELECT DISTINCT workspace, task_id FROM events")


def _seal(conn: sqlite3.Connection, workspace: str) -> None:
    conn.execute("INSERT OR IGNORE INTO search_dirty VALUES(?,?)", (workspace, _COMPLETE))


def _ready(conn: sqlite3.Connection, workspace: str) -> bool:
    if not installed(conn):
        return False
    # Пустая таблица отметок после потери индекса НЕ равна чистому индексу.
    # Даже новый корректный снимок хвоста не доказывает покрытие старых задач.
    markers = conn.execute("SELECT task_id FROM search_dirty WHERE workspace=? LIMIT 2", (workspace,)).fetchall()
    if len(markers) != 1 or markers[0][0] != _COMPLETE:
        return False
    tail = conn.execute("SELECT task_id, seq FROM events WHERE workspace=? ORDER BY seq DESC LIMIT 1",
                        (workspace,)).fetchone()
    if not tail:
        return True
    return bool(conn.execute("""
        SELECT 1 FROM search_snapshots s JOIN search_terms t USING(workspace, task_id)
        WHERE s.workspace=? AND s.task_id=? AND s.updated_seq=? AND t.token=?""",
        (workspace, tail[0], tail[1], "task:" + tail[0])).fetchone())


def _task_ids(conn: sqlite3.Connection, workspace: str) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT task_id FROM events WHERE workspace=? ORDER BY task_id", (workspace,))]


def _live_prefix(source: str, conditions: str | None, field: str) -> str:
    return "live:" + sha256(canonical([source, conditions, field]).encode()).hexdigest() + ":"


def review_candidates(conn: sqlite3.Connection, workspace: str, changes: list[dict], *, full_scan: bool) -> set[str]:
    """Два диапазона вокруг текущего значения: не читаем цепочки тысяч совпавших клиентов."""
    if not changes:
        return set()
    if full_scan or not _ready(conn, workspace):
        return set(_task_ids(conn, workspace))
    result = set()
    for item in changes:
        previous = next((name for name in IDENTITY if "previous_" + name in item), None)
        if previous:
            for conditions in (item["conditions"], None):
                term = _live_prefix(item["source"], conditions, previous) + item["previous_" + previous]
                rows = conn.execute("SELECT task_id FROM search_terms WHERE workspace=? AND token=?", (workspace, term))
                result.update(r[0] for r in rows)
            continue
        for field in IDENTITY:
            if field not in item:
                continue
            for conditions in (item["conditions"], None):
                prefix = _live_prefix(item["source"], conditions, field)
                term = prefix + item[field]
                # У токенов этого источника ровно один общий префикс. Точка с
                # запятой сразу после ':' в BINARY, включая значения Unicode.
                for lo, hi in ((prefix, term), (term, prefix[:-1] + ";")):
                    rows = conn.execute("SELECT task_id FROM search_terms WHERE workspace=? AND token>? AND token<?",
                                        (workspace, lo, hi))
                    result.update(r[0] for r in rows)
    return result


def source_candidates(conn: sqlite3.Connection, workspace: str, source: str, field: str | None = None,
                      value: str | None = None, *, full_scan: bool = False) -> list[str]:
    """Кандидаты, не решение о применимости. Проверка — по исходному журналу."""
    if field not in (None, "sha256", "version") or (field is None) != (value is None):
        raise ValueError("specify source only or source, identity field and value")
    if full_scan or not _ready(conn, workspace):
        return _task_ids(conn, workspace)
    token = source_token(source, field, value)
    return [r[0] for r in conn.execute(
        "SELECT task_id FROM search_terms WHERE workspace=? AND token=? ORDER BY task_id", (workspace, token))]


def _projection(packet: dict) -> tuple[tuple, set[str], set[str]]:
    task = packet["task"]
    workspace, task_id = task["workspace"], task["id"]
    keys, title, _ = document(packet)
    keys.add("task:" + task_id)
    keys.update("link:" + key for key in task.get("related", []))
    for row in packet["attempts"]:
        keys.add(source_token(row["source"]))
    withdrawn = {c["id"] for c in packet["claims"] if c["withdrawal"]}
    for row in packet["evidence"]:
        live = not row["withdrawal"] and row["claim"] not in withdrawn and row.get("applicability") not in UNUSABLE
        for field in IDENTITY:
            if field in row:
                keys.add(source_token(row["source"], field, row[field]))
                if live:
                    keys.add(_live_prefix(row["source"], row.get("conditions"), field) + row[field])
    raw = canonical(packet)
    retired = bool(task.get("rule", {}).get("retired"))
    snapshot = (workspace, task_id, task.get("version"), retired, task["updated_seq"],
                sha256(raw.encode()).hexdigest(), raw)
    return snapshot, keys, title


def update(conn: sqlite3.Connection, packet: dict) -> int:
    """Вызывать после записи события. До INSERT журналу нужна ensure_schema."""
    snapshot, keys, title = _projection(packet)
    workspace, task_id = snapshot[:2]
    # При продлении аренды или перепроверке меняется снимок, но обычно не
    # термы. Читаем покрывающий индекс одной задачи и пишем только дельту.
    before = dict(conn.execute("SELECT token, in_title FROM search_terms INDEXED BY search_by_task "
                               "WHERE workspace=? AND task_id=?", (workspace, task_id)))
    conn.executemany("DELETE FROM search_terms WHERE workspace=? AND token=? AND task_id=?",
                     ((workspace, term, task_id) for term in before.keys() - keys))
    conn.execute("INSERT OR REPLACE INTO search_snapshots VALUES(?,?,?,?,?,?,?)", snapshot)
    conn.executemany("INSERT OR REPLACE INTO search_terms VALUES(?,?,?,?)", (
        (workspace, key, task_id, key in title) for key in sorted(keys) if before.get(key) != (key in title)))
    conn.execute("DELETE FROM search_dirty WHERE workspace=? AND task_id IN (?,?)",
                 (workspace, task_id, ":v10:" + task_id))
    # И в обратную сторону: клиент старой версии должен перейти на журнал.
    conn.execute("DELETE FROM search_dirty WHERE workspace=? AND task_id GLOB ':complete:*' AND task_id<>?",
                 (workspace, _COMPLETE))
    # Полное покрытие известно только при первом событии пространства или
    # после атомарной перестройки. Остальные события не восстанавливают маркер.
    if packet["task"]["revision"] == 1 and not conn.execute(
            "SELECT 1 FROM events WHERE workspace=? LIMIT 1 OFFSET 1", (workspace,)).fetchone():
        _seal(conn, workspace)
    return len(keys)


def _cursor(conn: sqlite3.Connection, workspace: str) -> int:
    return conn.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE workspace=?", (workspace,)).fetchone()[0]


def rebuild(conn: sqlite3.Connection, workspace: str, read: Read, *,
            encoder_dir: str | Path | None = None) -> dict:
    from . import embeddings

    ensure_schema(conn)
    writer = embeddings.Writer(conn, encoder_dir) if encoder_dir is not None else None
    embeddings.clear(conn, workspace)
    for table in ("search_terms", "search_snapshots", "search_dirty"):
        conn.execute(f"DELETE FROM {table} WHERE workspace=?", (workspace,))
    tasks = _task_ids(conn, workspace)
    terms = 0
    for key in tasks:
        packet = read(key)
        terms += update(conn, packet)
        if writer:
            writer.add(packet)
    _seal(conn, workspace)
    result = {"workspace": workspace, "cursor": _cursor(conn, workspace), "tasks": len(tasks), "terms": terms}
    if writer:
        result["encoder"] = {"fingerprint": writer.encoder.fingerprint, "vectors": writer.count}
    return result


class _InvalidSnapshot(Exception):
    """Чтение нужно повторить из журнала, не смешивая результаты."""


def _snapshot(conn: sqlite3.Connection, workspace: str, task_id: str) -> dict:
    row = conn.execute("""
        SELECT s.packet, s.checksum, e.digest FROM search_snapshots s
        JOIN events e ON e.seq=s.updated_seq AND e.workspace=s.workspace AND e.task_id=s.task_id
        WHERE s.workspace=? AND s.task_id=?""", (workspace, task_id)).fetchone()
    if not row or sha256(row[0].encode()).hexdigest() != row[1]:
        raise _InvalidSnapshot
    packet = json.loads(row[0])
    task = packet["task"]
    if (task["workspace"], task["id"], task["head"]) != (workspace, task_id, row[2]):
        raise _InvalidSnapshot
    if rules.legacy_origin(task, packet["claims"]):
        raise _InvalidSnapshot
    return packet


def has_corrections(conn: sqlite3.Connection, workspace: str) -> bool:
    return conn.execute("SELECT 1 FROM events WHERE workspace=? AND request_key GLOB ? "
                        "AND action='completed' LIMIT 1", (workspace, CORRECTION_PREFIX + "*")).fetchone() is not None


def _corrected(conn: sqlite3.Connection, workspace: str, hits: dict) -> set[str]:
    """Проверяем только кандидатов, используя индекс ключей самого журнала."""
    if not hits or not has_corrections(conn, workspace):
        return set()
    keys = [CORRECTION_PREFIX + key for key in hits]
    corrected = set()
    for start in range(0, len(keys), 500):
        batch = keys[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        rows = conn.execute(f"SELECT task_id FROM events WHERE workspace=? AND request_key IN ({placeholders}) "
                            "AND action='completed'", (workspace, *batch))
        corrected.update(row[0] for row in rows)
    return corrected


def _postings(conn, workspace, query, focus, version, read, refresh, *, for_use):
    """Фильтр по индексу без отсечения: применимость проверяется на проекции задачи."""
    links = set()
    if focus:
        links.update(("task:" + focus["id"], "link:" + focus["id"]))
        links.update("task:" + key for key in focus.get("related", []))
        # 2.7.4 воспроизводит отзыв, но при переиндексации теряет обратную ссылку.
        rows = conn.execute("SELECT task_id FROM events WHERE workspace=? AND request_key GLOB ? "
                            "AND action='reopened'", (workspace, REPLACEMENT_PREFIX + focus["id"] + ":*"))
        links.update("task:" + row[0] for row in rows)
    scores = query.vectors.from_index(conn, workspace, read) if query.vectors else {}
    terms = sorted(query.terms.keys() | links | {"task:" + key for key in scores})
    hits = {}
    for start in range(0, len(terms), 500):
        batch = terms[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        rows = conn.execute(f"""
            SELECT t.task_id, t.token, t.in_title, s.version, s.updated_seq, s.retired
            FROM search_terms t JOIN search_snapshots s USING(workspace, task_id)
            WHERE t.workspace=? AND t.token IN ({placeholders})""", (workspace, *batch))
        for key, token, title, actual, seq, retired in rows:
            if key in refresh or (retired and not (focus and key == focus["id"])):
                continue
            # В индексе метка общая для свидетельств и попыток. Одна попытка
            # без такого свидетельства не получает приоритета точного пути.
            if not for_use and token == query.path_token and not any(
                    source_token(obs["source"]) == token for obs in read(key)["evidence"]):
                continue
            if key not in hits:
                hits[key] = (set(), set(), version is not None and version == actual, seq)
            hits[key][0].add(token)
            if title:
                hits[key][1].add(token)

    # При пересмотре из другой рабочей копии слова самой сверки
    # могут отличаться. Уточнить надо и отсутствующие в индексе совпадения.
    for key in refresh:
        packet = read(key)
        task = packet["task"]
        if task.get("rule", {}).get("retired") and not (focus and key == focus["id"]):
            continue
        keys, titles, _ = document(packet)
        keys.add("task:" + key)
        keys.update("link:" + other for other in task.get("related", []))
        found = keys.intersection(terms)
        if found:
            same = version is not None and version == task.get("version")
            hits[key] = (found, found & titles, same, task["updated_seq"])

    if query.require_match:
        # Отбор до границы страницы, limit и подсчёта пропусков. Фокус
        # и прямые связи добавлены по адресу, а не по сходству с текстом.
        for key in list(hits):
            found = hits[key][0]
            if not links.isdisjoint(found):
                continue
            if for_use:
                # Кандидат-вариант может требовать целого упоминания, расширение
                # может быть отдельным словом. Уточняем оба в _match при чтении.
                if not query.check_variant(found) and not query.matches(found, scores.get(key)):
                    del hits[key]
                continue
            packet = None
            if query.check_variant(found) or (query.suffix and (key in refresh or conn.execute(
                    "SELECT 1 FROM search_terms INDEXED BY search_by_task "
                    "WHERE workspace=? AND task_id=? AND token GLOB ? LIMIT 1",
                    (workspace, key, "code:*" + query.suffix)).fetchone())):
                packet = read(key)
            if not query.matches(found, scores.get(key), packet):
                del hits[key]
    return hits, links, scores


def _ranked(conn: sqlite3.Connection, workspace: str, query: Query, focus: dict | None,
            version: str | None, limit: int, read: Read, after: str | None,
            refresh: set[str]) -> tuple[list[str], int]:
    """В информационном режиме отбор не зависит от применимости."""
    hits, links, scores = _postings(conn, workspace, query, focus, version, read, refresh, for_use=False)

    superseded = _corrected(conn, workspace, hits)

    def rank(key: str):
        found, title, same, seq = hits[key]
        if focus and key == focus["id"]:
            relation = "focus"
        else:
            relation = "search" if links.isdisjoint(found) else "linked"
        return query.rank(relation, same, found, title, seq, scores.get(key),
                          superseded=key in superseded)

    if after is None:
        top = nlargest(limit, hits, key=rank)
        return top, len(hits) - len(top)
    if after not in hits:
        raise _InvalidSnapshot
    boundary = rank(after)
    count = 0

    def remaining():
        nonlocal count
        for key in hits:
            score = rank(key)
            if score < boundary:
                count += 1
                yield score, key

    top = [key for _, key in nlargest(limit, remaining())]
    return top, count - len(top)


def _path_shortlist(conn, workspace, query, hits, scores, limit, load):
    """Уточнять все возможные адреса, а у совпадений по частям отбирать по индексу."""
    addresses = {"id:" + name for name in query.paths}
    possible, hints = [], {}
    for key, posting in hits.items():
        if addresses.isdisjoint(posting[0]):
            hints[key] = posting
        else:
            possible.append(key)
    if not hints:
        return possible, 0

    # Любое свидетельство с буквальным адресом опережает все подсказки.
    # Метка попытки сама по себе место на странице не занимает.
    slots = limit
    for key in possible:
        if query.path_token in hits[key][0] and any(
                obs["source"] == query.query for obs in load(key)["evidence"]):
            slots -= 1
            if not slots:
                return possible, len(hints)

    superseded = _corrected(conn, workspace, hints)

    def rank(key):
        found, title, same, seq = hints[key]
        return address_hint_rank(query, found, title, same, seq, scores.get(key), key in superseded)

    top = nlargest(slots, hints, key=rank)
    return possible + top, len(hints) - len(top)


def _loader(conn, workspace, read, refresh, guard, *, indexed):
    @lru_cache(maxsize=20 if indexed else 0)
    def load(key: str) -> dict:
        if indexed and not (refresh and key in refresh):
            packet = _snapshot(conn, workspace, key)
            # У старого клиента в снимке может быть только отзыв. Сверяем адрес по журналу.
            if "superseded_by" not in packet["task"] and any(
                    row["id"] == "note" and row["withdrawal"] for row in packet["claims"]):
                packet = read(key)
        else:
            packet = read(key)
        if guard:
            guard(packet)
        return packet

    return load


def step_matches(conn, workspace, read, *, query, version, conditions, case_sensitive, full_scan, refresh,
                 guard, origin_guard, encoder_dir=None):
    """Тот же выбор на снимке, что в context для применения. Для пути нужен полный адрес."""
    def select(indexed):
        load = _loader(conn, workspace, read, refresh, guard, indexed=indexed)
        literal = "/" in query or "\\" in query or explicit_name(query)
        terms = Query(query, None, True, encoder_dir=None if literal else encoder_dir, full_scan=full_scan,
                      require_match=True, for_use=True, case_sensitive=case_sensitive)
        if not indexed:
            ids = _task_ids(conn, workspace)
            if terms.vectors:
                terms.vectors.from_packets(load(key) for key in ids)
        elif terms.paths:
            tokens = {"id:" + name for name in terms.paths}
            if not case_sensitive:
                tokens.update("fold:" + name.casefold() for name in terms.paths)
            placeholders = ",".join("?" for _ in tokens)
            # DISTINCT здесь может заставить SQLite пройти все термы по search_by_task.
            # Объединяем только совпадения разных написаний пути до загрузки задач.
            rows = conn.execute(
                f"SELECT task_id FROM search_terms WHERE workspace=? AND token IN ({placeholders})",
                (workspace, *tokens))
            ids = dict.fromkeys(row[0] for row in rows)
        else:
            ids, _, _ = _postings(conn, workspace, terms, None, version, load, refresh, for_use=True)
        best = None
        count = 0
        for key in ids:
            packet = load(key)
            if terms.paths and not terms.path_evidence(packet)[1]:
                continue
            match = _match(packet, None, terms, version, conditions=conditions, for_use=True,
                           origin_guard=origin_guard)
            if not match:
                continue
            count += 1
            if best is None or match.rank > best.rank:
                best = match
        return best, max(0, count - 1), terms.vectors.info if terms.vectors else None

    if not full_scan and _ready(conn, workspace):
        try:
            return select(True)
        except _InvalidSnapshot:
            pass
    return select(False)


def context(conn: sqlite3.Connection, workspace: str, read: Read, *, query: str | None, task_id: str | None,
            version: str | None, conditions: str | None, limit: int, max_bytes: int, since: int | None,
            semantic: bool | list[list[str]] = False, full_scan: bool = False, refresh: set[str] | None = None,
            notices: dict | None = None, encoder_dir: str | Path | None = None,
            guard: Callable[[dict], None] | None = None, for_use: bool = False, fit_compact: bool = False,
            share_sources: bool = False,
            page: str | None = None, snapshot_key: SnapshotKey | None = None,
            origin_guard: Callable | None = None, require_match: bool = False, evidence_mode: str = "full",
            explain: bool = False) -> dict:
    if type(full_scan) is not bool:
        raise ValueError("full_scan must be boolean")
    if type(for_use) is not bool:
        raise ValueError("for_use must be boolean")
    if type(fit_compact) is not bool:
        raise ValueError("fit_compact must be boolean")
    cursor = _cursor(conn, workspace)

    def render(indexed: bool) -> dict:
        load = _loader(conn, workspace, read, refresh, guard, indexed=indexed)
        pinned = load(task_id) if task_id is not None else None
        focus = pinned["task"] if pinned else None

        def packets(ids):
            for key in ids:
                packet = pinned if key == task_id else load(key)
                if since is not None:
                    prior = conn.execute("SELECT COALESCE(MAX(revision),0) FROM events "
                                         "WHERE workspace=? AND task_id=? AND seq<=?",
                                         (workspace, key, since)).fetchone()[0]
                    packet = {**packet, "since_revision": prior, "since_seq": since}
                yield packet

        def shortlist(terms: Query, effective_version: str | None, effective_conditions: str | None, after: str | None):
            if pinned and terms.paths:
                # Контекст связей уместен только для адреса, найденного в самом фокусе.
                active = {row["id"] for row in pinned["claims"] if not row["withdrawal"]}
                _, observations = terms.path_evidence(pinned)
                terms.focus_has_path = any(obs["claim"] in active and not obs["withdrawal"] for obs in observations)
            if not indexed:
                ids = _task_ids(conn, workspace)
                if terms.vectors:
                    # Отдельный проход по тому же снимку вместо хранения всех
                    # громоздких пакетов в памяти для вычисления общего порога.
                    terms.vectors.from_packets(packets(ids))
                return packets(ids), 0, load(after) if after is not None else None
            if for_use:
                hits, _, scores = _postings(conn, workspace, terms, focus, effective_version, load,
                                            refresh or set(), for_use=True)
                if after is not None and after not in hits:
                    raise _InvalidSnapshot
                if terms.paths and not (focus or after or terms.suffix) and len(hits) > limit:
                    ids, omitted = _path_shortlist(conn, workspace, terms, hits, scores, limit, load)
                    return packets(ids), omitted, None
                return packets(hits), 0, load(after) if after is not None else None
            ids, omitted = _ranked(conn, workspace, terms, focus, effective_version, limit, load,
                                   after, refresh or set())
            return packets(ids), omitted, None

        return assemble((), workspace=workspace,
                        cursor=cursor, query=query, focus=focus, version=version, conditions=conditions,
                        limit=limit, max_bytes=max_bytes, since=since, semantic=semantic, notices=notices,
                        encoder_dir=encoder_dir, full_scan=full_scan, for_use=for_use,
                        shortlist=shortlist, fit_compact=fit_compact, share_sources=share_sources,
                        page=page, snapshot_key=snapshot_key,
                        origin_guard=origin_guard, require_match=require_match, evidence_mode=evidence_mode,
                        explain=explain)

    if not full_scan and _ready(conn, workspace):
        try:
            return render(True)
        except _InvalidSnapshot:
            pass
    return render(False)
