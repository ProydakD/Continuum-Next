"""FULL public storage. Индекс, проверка условий и упаковка — код исследования."""

from base64 import b85decode, b85encode
from collections import defaultdict
import json
from pathlib import Path
import sqlite3
import zlib

from ..memory import load_store
from .selection import key, pack


def pages(events):
    # Лимит двух полей Store — 2000 символов каждое. Сжатие только в БД;
    # поиск по токенам ядра здесь не применяется. Выдача всегда несжатая.
    for offset in range(0, len(events), 48):
        batch = events[offset:offset + 48]
        text = b85encode(zlib.compress(pack(batch))).decode("ascii")
        if len(text) > 4000:
            if len(batch) == 1:
                raise ValueError("event exceeds the Worlds/1 page bound")
            half = len(batch) // 2
            yield from pages(batch[:half])
            yield from pages(batch[half:])
        else:
            half = len(text) // 2
            yield text[:half], text[half:]


class Full:
    def __init__(self, path, wheel=None):
        self.store = load_store(wheel).Store(path, actor="retrieval", strict=True)
        # Только держатель WAL и измерение плана; не читать строки в обход Store.
        self.reader = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        self.reader.execute("PRAGMA journal_mode").fetchone()
        self.by_key = defaultdict(dict)
        self.by_id = {}
        self.seq = self.rows = self.queries = self.pages_read = 0
        self.selected_at = None
        self._refresh()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.reader.close()

    def _refresh(self):
        cursor = None
        while True:
            page = self.store.changes(after_seq=self.seq, at_seq=cursor, limit=100, include_cursor=True)
            self.queries += 1
            cursor = page["cursor"]
            for change in page["events"]:
                if change["action"] != "created" or change["payload"]["title"] != "retrieval/1":
                    raise ValueError("foreign page")
                self.pages_read += 1
                body = change["payload"]
                page_bytes = b85decode(body["objective"] + body["next_step"])
                for row in json.loads(zlib.decompress(page_bytes)):
                    old = self.by_id.get(row["id"])
                    if old is not None:
                        del self.by_key[key(old)][row["id"]]
                    self.by_key[key(row)][row["id"]] = row
                    self.by_id[row["id"]] = row
                    self.rows += 1
            self.seq = page["next_seq"]
            if not page["has_more"]:
                break

    def build(self, events):
        if self.seq:
            raise ValueError("nonempty journal")
        for a, b in pages(events):
            self.store.create_task("retrieval/1", a, b)
        self._refresh()
        if len(self.by_id) != len(events):
            raise ValueError("event count mismatch")

    def put(self, event):
        self.store.create_task("retrieval/1", *next(pages([event])))
        self._refresh()

    def withdraw(self, identifier):
        self.put(dict(self.by_id[identifier], active=False))

    def candidates(self, query):
        self._refresh()
        self.selected_at = self.seq
        result = list(self.by_key.get(key(query), {}).values())
        self.rows += len(result)
        return result

    def read(self, ids):
        self._refresh()
        if self.selected_at is not None and self.selected_at != self.seq:
            raise ValueError("stale snapshot")
        self.rows += len(ids)
        return [self.by_id[identifier] for identifier in ids]

    def metrics(self):
        return dict(rows=self.rows, queries=self.queries, generation=self.seq,
                    native_pages=self.pages_read, entries=len(self.by_id), keys=len(self.by_key))

    def snapshot(self):
        self._refresh()
        return list(self.by_id.values())

    def plans(self, query):
        plans = self.reader.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM events WHERE workspace=? AND seq>? AND seq<=? "
            "AND (? IS NULL OR task_id=?) ORDER BY seq LIMIT ?",
            ("lab", 0, self.seq, None, None, 101))
        return {"changes": [list(r) for r in plans], "lookup": "dict(source,field,version,env) -> dict(id)"}
