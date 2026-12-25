"""Физический журнал Transfer4. В FULL единственный источник операций — Store."""
from __future__ import annotations

import base64
import json
import zlib
from hashlib import sha256
from pathlib import Path

from continuum_next.store import IntegrityError, Store


VERSION = "continuum.transfer/4"
ZERO = "0" * 64


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def extend(previous: str, payload: bytes) -> str:
    return sha256(bytes.fromhex(previous) + payload).hexdigest()


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise IntegrityError(message)


def _parts(raw: bytes) -> list[str]:
    # Ограничение публичного publish_rule: 1500 символов в text.
    text = raw.decode("utf-8")
    if len(text) <= 1500:
        return [text]
    packed = base64.b64encode(zlib.compress(raw)).decode("ascii")
    return ["z:" + packed[i:i + 1496] for i in range(0, len(packed), 1496)]


def _rule(seq: int, text: str, part: int, count: int, digest: str) -> dict:
    return dict(key=f"t4.{seq}", text=text, kind="business", scope="transfer4",
                source=f"transfer4.batch.{seq - part + 1}", conditions="synthetic",
                reason=f"{part}/{count}", sha256=digest, project_version=VERSION)


def _read_packet(parts: list[str], digest: str) -> list[dict]:
    if parts[0].startswith("z:"):
        encoded = "".join(part.removeprefix("z:") for part in parts)
        raw = zlib.decompress(base64.b64decode(encoded, validate=True))
    else:
        raw = parts[0].encode("utf-8")
    _check(sha256(raw).hexdigest() == digest, "Store batch digest mismatch")
    rows = json.loads(raw)
    _check(isinstance(rows, list) and rows and canonical(rows) == raw, "invalid Store batch")
    return rows


class Journal:
    """Снимок привязан к числу событий, их головам и логической цепочке."""

    def __init__(self, path: Path, mode: str, inference: bool, page_size: int, *, create: bool):
        self.page_size = page_size
        self.seal = path / "memory.json"
        self.log = path / ("ledger.sqlite3" if mode == "FULL" else "journal.jsonl")
        self.store = None
        config = dict(version=VERSION, mode=mode, inference=inference)
        fresh = not self.seal.exists()
        if fresh:
            _check(create and not (path / "ledger.sqlite3").exists()
                   and not (path / "journal.jsonl").exists(), "memory seal missing")
            path.mkdir(parents=True, exist_ok=True)
            self.state = dict(**config, revision=0, digest=ZERO, cursor=0, head=ZERO)
        else:
            try:
                self.state = json.loads(self.seal.read_bytes())
            except ValueError as error:
                raise IntegrityError("malformed memory seal") from error
            _check(isinstance(self.state, dict)
                   and self.state.keys() == config.keys() | {"revision", "digest", "cursor", "head"},
                   "invalid memory seal")
            _check(all(self.state[k] == v for k, v in config.items())
                   and type(self.state["inference"]) is bool, "memory configuration changed")
            _check(all(type(self.state[k]) is int and self.state[k] >= 0 for k in ("revision", "cursor")),
                   "invalid memory sequence")
            _check(self.log.is_file(), "memory ledger missing")
        if mode == "FULL":
            self.store = Store(self.log, actor="transfer4", strict=True, create=fresh)
        elif fresh:
            self.log.touch(exist_ok=False)
        if fresh:
            self._seal(self.state)

    def _seal(self, state: dict) -> None:
        staging = self.seal.with_suffix(".pending")
        staging.write_bytes(canonical(state) + b"\n")
        staging.replace(self.seal)
        self.state = state

    def _check_seal(self) -> None:
        _check(self.seal.read_bytes() == canonical(self.state) + b"\n", "memory seal changed")

    def append(self, rows: list[dict], digest: str) -> None:
        self._check_seal()
        cursor, head = self.state["cursor"], self.state["head"]
        if self.store:
            raw = canonical(rows)
            parts = _parts(raw)
            checksum = sha256(raw).hexdigest()
            for number, text in enumerate(parts, 1):
                cursor += 1
                entry = _rule(cursor, text, number, len(parts), checksum)
                result = self.store.publish_rule(**entry, expected_revision=0)
                _check(result["usable"] and result["current"] and result["seq"] == cursor,
                       "Store publication not usable or sequence changed")
                head = extend(head, bytes.fromhex(result["head"]))
        else:
            with self.log.open("r+b") as stream:
                stream.seek(0, 2)
                for row in rows:
                    line = canonical(row) + b"\n"
                    stream.write(line)
                    cursor += 1
                    head = extend(head, line)
        self._seal(dict(self.state, cursor=cursor, head=head,
                        revision=self.state["revision"] + len(rows), digest=digest))

    def _check_rules(self, heads: dict[str, str]) -> None:
        # Наличие в changes ещё не означает, что правило применимо сейчас.
        before, digest = None, None
        remaining = len(heads)
        while remaining:
            page = self.store.project_rules(scope="transfer4", strict=True, conditions="synthetic",
                                            version=VERSION, before_seq=before, digest=digest, limit=100)
            digest = page["digest"]
            _check(page["rules"], "missing Store publications")
            for rule in page["rules"]:
                _check(rule["seq"] == remaining and rule["head"] == heads[rule["id"]]
                       and rule["current"] and rule["usable"], "Store publication no longer applicable")
                remaining -= 1
            before = page["before_seq"]
            _check((before is None) == (remaining == 0), "incomplete Store rule page")

    def _read_store(self, accept) -> tuple[str, str, list[dict]]:
        cursor, after, head = None, 0, ZERO
        heads, pages, parts = {}, [], []
        while True:
            at_seq = cursor
            page = self.store.changes(after_seq=after, limit=self.page_size,
                                      at_seq=at_seq, include_cursor=True)
            if cursor is None:
                cursor = page["cursor"]
            _check(cursor == self.state["cursor"] == page["cursor"] == page["latest_seq"],
                   "Store cursor changed")
            pages.append(dict(after_seq=after, at_seq=at_seq, cursor=cursor,
                              latest_seq=page["latest_seq"], next_seq=page["next_seq"],
                              has_more=page["has_more"], events=len(page["events"])))
            for event in page["events"]:
                after += 1
                _check(event["seq"] == after and event["revision"] == 1
                       and event["action"] == "rule_published" and event["actor"] == "transfer4"
                       and event["task_id"] not in heads, "unexpected or missing Store event")
                heads[event["task_id"]] = event["digest"]
                head = extend(head, bytes.fromhex(event["digest"]))
                rule = event["payload"]["rule"]
                if not parts:
                    count = int(rule["reason"].split("/")[1])
                    checksum = rule["sha256"]
                parts.append(rule["text"])
                _check(rule == _rule(after, rule["text"], len(parts), count, checksum),
                       "invalid Store batch reference")
                if len(parts) == count:
                    for row in _read_packet(parts, checksum):
                        accept(row)
                    parts = []
            _check(page["next_seq"] == after and page["has_more"] == (after < cursor)
                   and (not page["has_more"] or page["events"]), "invalid Store pagination")
            if not page["has_more"]:
                break
        _check(not parts and after == cursor, "incomplete Store batch")
        # Сверяем именно набор прочитанных голов с независимым replay ядра.
        anchor = sha256(canonical(dict(workspace="lab", heads=heads))).hexdigest()
        audit = self.store.audit(anchor=anchor, diagnostics=True)
        _check(audit["strict"] and audit["tasks"] == audit["events"] == cursor, "Store audit failed")
        self._check_rules(heads)
        return head, audit["anchor"], pages

    def read(self, index) -> dict:
        try:
            if self.store:
                head, anchor, pages = self._read_store(index.apply)
            else:
                head, pages, count = ZERO, [], 0
                with self.log.open("rb") as stream:
                    for line in stream:
                        row = json.loads(line)
                        _check(canonical(row) + b"\n" == line, "noncanonical journal entry")
                        index.apply(row)
                        head = extend(head, line)
                        count += 1
                _check(count == self.state["cursor"], "journal length changed")
                anchor = head
            self._check_seal()
            _check(head == self.state["head"] and index.revision == self.state["revision"]
                   and index.digest == self.state["digest"], "memory history changed")
        except (ValueError, KeyError, TypeError, IndexError, zlib.error) as error:
            raise IntegrityError("malformed memory history") from error
        size = self.log.stat().st_size + self.seal.stat().st_size
        return dict(mode=self.state["mode"], strict=self.store is not None, revision=index.revision,
                    digest=index.digest, events=self.state["cursor"], cursor=self.state["cursor"],
                    anchor=anchor, pages=len(pages), page_log=pages, bytes=size)
