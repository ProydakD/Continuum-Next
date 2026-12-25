"""Проверяемая память Transfer4: один граф над обычным журналом и strict Store."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from continuum_next.store import IntegrityError

from .memory_journal import ZERO, Journal, canonical, extend


def _name(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("nonempty name required")
    return value


def _json(value) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON object keys must be strings")
            _json(child)
    elif isinstance(value, list):
        for child in value:
            _json(child)
    elif value is not None and type(value) not in (str, bool, int, float):
        raise ValueError("plain JSON values required")


@dataclass
class _Index:
    enabled: set[str]
    revision: int = 0
    digest: str = ZERO
    records: dict[str, dict] = field(default_factory=dict)
    children: dict[str, set[str]] = field(default_factory=dict)
    releases: set[str] = field(default_factory=set)

    def _affected(self, key: str) -> list[str]:
        if key not in self.records:
            return []
        found, queue = {key}, [key]
        while queue:
            for child in self.children.get(queue.pop(), ()):
                if child not in found:
                    found.add(child)
                    queue.append(child)
        # Каждый потомок опубликован после всех своих опор.
        return sorted(found, key=lambda k: self.records[k]["revision"])

    def _check_put(self, row: dict, affected: list[str]) -> None:
        kind, refs = row["kind"], row["dependencies"]
        if kind not in self.enabled or not isinstance(row["metadata"], dict):
            raise ValueError("invalid or disabled record")
        if (kind == "rule") != bool(refs):
            raise ValueError("only rules require a nonempty basis")
        if affected and self.records[row["key"]]["kind"] != kind:
            raise ValueError("cannot change the kind of a live record")
        if refs.keys() & set(affected):
            raise ValueError("cyclic dependency")
        for key, revision in refs.items():
            basis = self.records.get(key)
            if (basis is None or basis["kind"] == "constraint"
                    or type(revision) is not int or basis["revision"] != revision):
                raise ValueError(f"missing or stale basis: {key}")

    def apply(self, row: dict) -> list[str]:
        # И запись, и холодное воспроизведение проходят один автомат.
        op, key = row["op"], _name(row["key"])
        if row["revision"] != self.revision + 1:
            raise ValueError("memory revision out of sequence")
        affected = self._affected(key)
        blocked = affected and self.records[key]["kind"] == "constraint"
        if op == "release":
            if not blocked or _name(row["evidence_id"]) in self.releases:
                raise ValueError("active constraint and fresh evidence ID required")
        elif blocked:
            raise ValueError("use release to remove an independent constraint")
        elif op == "put":
            self._check_put(row, affected)
        elif op == "revoke" and affected:
            _name(row["reason"])
        else:
            raise ValueError("invalid revocation")

        digest = extend(self.digest, canonical(row))
        for target in reversed(affected):
            for parent in self.records.pop(target)["dependencies"]:
                self.children[parent].remove(target)
                if not self.children[parent]:
                    del self.children[parent]
        if op == "put":
            self.records[key] = {k: v for k, v in row.items() if k != "op"}
            for parent in row["dependencies"]:
                self.children.setdefault(parent, set()).add(key)
        elif op == "release":
            self.releases.add(row["evidence_id"])
        self.revision += 1
        self.digest = digest
        return affected


class Memory:
    """Однописательская память одного синтетического проекта и одной ветви."""

    def __init__(self, path: Path, mode: str = "FULL", *, inference: bool = True,
                 page_size: int = 100, batch_size: int = 1):
        if mode not in ("FULL", "RULES", "INDEX", "GUARD") or type(inference) is not bool:
            raise ValueError("invalid mode or inference setting")
        if type(page_size) is not int or not 1 <= page_size <= 100:
            raise ValueError("page_size must be 1..100")
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("batch_size must be positive")
        self.path, self.mode, self.inference = Path(path), mode, inference
        self.page_size, self.batch_size = page_size, batch_size
        self._enabled = {"constraint"}
        if mode != "GUARD":
            self._enabled.add("fact")
        if inference and mode in ("FULL", "RULES"):
            self._enabled.add("rule")
        self._pending = []
        self._closed = False
        self._load(create=True)

    def _load(self, *, create: bool) -> dict:
        journal = Journal(self.path, self.mode, self.inference, self.page_size, create=create)
        rebuilt = _Index(self._enabled)
        receipt = journal.read(rebuilt)
        if not create and (self._index != rebuilt or self._journal.state != journal.state):
            raise IntegrityError("live memory and replay differ")
        self._journal, self._index = journal, rebuilt
        return receipt

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("memory is closed; reopen before use")

    def _append(self, op: str, key: str, **fields) -> list[str]:
        row = dict(op=op, revision=self._index.revision + 1, key=key, **fields)
        affected = self._index.apply(row)
        self._pending.append(row)
        if len(self._pending) >= self.batch_size:
            self.flush()
        return affected

    def put(self, key: str, value, *, kind: str = "fact",
            dependencies: list[str] | dict[str, int] | None = None,
            metadata: dict | None = None) -> int | None:
        self._require_open()
        if kind not in ("fact", "rule", "constraint"):
            raise ValueError("unknown kind")
        if self._index.records.get(_name(key), {}).get("kind") == "constraint":
            raise ValueError("use release to remove an independent constraint")
        if kind not in self._enabled:
            return None
        if dependencies is None:
            refs = {}
        elif isinstance(dependencies, dict):
            refs = dependencies.copy()
        elif isinstance(dependencies, list):
            refs = {_name(k): self._index.records.get(k, {}).get("revision") for k in dependencies}
            if len(refs) != len(dependencies):
                raise ValueError("duplicate basis")
        else:
            raise ValueError("dependencies must be a list of keys or a revision map")
        _json(value)
        _json(metadata)
        self._append("put", key, kind=kind, value=deepcopy(value), dependencies=refs,
                     metadata={} if metadata is None else deepcopy(metadata))
        return self._index.revision

    def revoke(self, key: str, reason: str = "revoked") -> list[str]:
        self._require_open()
        if _name(key) not in self._index.records:
            return []
        return self._append("revoke", key, reason=reason)

    def release(self, key: str, *, evidence_id: str) -> int:
        self._require_open()
        self._append("release", key, evidence_id=evidence_id)
        return self._index.revision

    def keys(self, kind: str | None = None) -> list[str]:
        self._require_open()
        return [k for k, row in self._index.records.items() if kind is None or row["kind"] == kind]

    def record(self, key: str) -> dict | None:
        self._require_open()
        return deepcopy(self._index.records.get(key))

    def get(self, key: str, default=None):
        self._require_open()
        row = self._index.records.get(key)
        return default if row is None else deepcopy(row["value"])

    def valid(self, key: str, revision: int) -> bool:
        self._require_open()
        row = self._index.records.get(key)
        return row is not None and type(revision) is int and revision == row["revision"]

    def flush(self) -> None:
        self._require_open()
        if self._pending:
            # При частичной записи нельзя продолжать с неподтверждённым индексом.
            self._closed = True
            self._journal.append(self._pending, self._index.digest)
            self._pending.clear()
            self._closed = False

    def audit(self) -> dict:
        self.flush()
        self._closed = True
        receipt = self._load(create=False)
        self._closed = False
        return receipt

    def restart(self) -> Memory:
        if not self._closed:
            self.flush()
        self._closed = True
        self._load(create=False)
        self._closed = False
        return self

    def close(self) -> None:
        if not self._closed:
            self.flush()
            self._closed = True

    def __enter__(self) -> Memory:
        self._require_open()
        return self

    def __exit__(self, *exc) -> None:
        self.close()
