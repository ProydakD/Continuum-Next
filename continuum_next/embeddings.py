"""Опциональная локальная модель. Сеть и пути, записанные в журнале, не используются."""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from statistics import median

from .ledger import canonical, unique_fields

_TOKENS = 128
_DIMENSIONS = 384
_VECTOR_BYTES = 4 * _DIMENSIONS
_MAX_CHARS = 8192
_FORMAT = "continuum.bert-mean/1"
_MAX_UNCACHED = 64


class EncoderError(ValueError):
    """Поиск по словам остаётся доступен при отсутствии модели или её кэша."""


def _policy(directory: Path, fingerprint: str) -> dict:
    path = directory / "retrieval.json"
    if not path.exists():
        return {}
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024:
            raise ValueError
        spec = json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
        if not isinstance(spec, dict) or not spec or type(spec.get("title_vector", False)) is not bool:
            raise ValueError
        if set(spec) == {"title_vector"}:
            return spec
        if set(spec) - {"title_vector"} != {"fingerprint", "min_cosine"}:
            raise ValueError
        floor = spec["min_cosine"]
        if spec["fingerprint"] != fingerprint or type(floor) is not float or not 0.3 <= floor < 1:
            raise ValueError
        return spec
    except (ValueError, OSError, RecursionError) as exc:
        raise EncoderError("invalid or outdated retrieval.json for this encoder") from exc


def _document(packet: dict) -> str:
    task = packet["task"]
    parts = [task["title"], task["objective"]]
    parts.extend(row["text"] for row in packet["claims"] if not row["withdrawal"])
    parts.extend(row["text"] for row in packet["evidence"] if not row["withdrawal"])
    parts.extend([task["result"], task["next_step"]])
    return "\n".join(parts)[:_MAX_CHARS]


class _Encoder:
    def __init__(self, path: Path):
        try:
            import numpy as np
            import onnxruntime as ort
            import tokenizers
        except (ImportError, OSError) as exc:
            raise EncoderError("local encoder requires the semantic extra: numpy, onnxruntime and tokenizers") from exc
        # Загружаем ровно те байты, для которых вычисляем идентификатор. Не даём
        # движку путь, относительно которого граф мог бы запрашивать другие файлы.
        model = (path / "model.onnx").read_bytes()
        vocabulary = (path / "tokenizer.json").read_bytes()
        identity = [_FORMAT, _TOKENS, _DIMENSIONS, _MAX_CHARS,
                    sha256(model).hexdigest(), sha256(vocabulary).hexdigest(),
                    np.__version__, ort.__version__, tokenizers.__version__]
        self.fingerprint = sha256(canonical(identity).encode()).hexdigest()
        self.np = np
        try:
            self.tokenizer = tokenizers.Tokenizer.from_str(vocabulary.decode("utf-8"))
            self.tokenizer.enable_truncation(max_length=_TOKENS)
            self.tokenizer.no_padding()
            options = ort.SessionOptions()
            options.intra_op_num_threads = 1
            options.inter_op_num_threads = 1
            options.log_severity_level = 3
            self.model = ort.InferenceSession(model, sess_options=options, providers=["CPUExecutionProvider"])
        except Exception as exc:
            raise EncoderError("cannot load local ONNX encoder or tokenizer") from exc
        inputs = {x.name for x in self.model.get_inputs()}
        outputs = {x.name: x.shape[-1] for x in self.model.get_outputs() if x.shape}
        if (inputs != {"input_ids", "attention_mask", "token_type_ids"}
                or outputs.get("last_hidden_state") != _DIMENSIONS):
            raise EncoderError("expected a BERT encoder with 384-dimensional last_hidden_state")

    def encode(self, text: str) -> bytes:
        # Одна запись на запуск: длина входа не зависит от соседних документов
        # при переходе от полного чтения к точечной переиндексации.
        np = self.np
        try:
            tokens = self.tokenizer.encode(text)
            inputs = {"input_ids": np.asarray([tokens.ids], dtype=np.int64),
                      "attention_mask": np.asarray([tokens.attention_mask], dtype=np.int64),
                      "token_type_ids": np.asarray([tokens.type_ids], dtype=np.int64)}
            hidden = self.model.run(["last_hidden_state"], inputs)[0][0]
            vector = hidden[inputs["attention_mask"][0] != 0].mean(axis=0, dtype=np.float64)
        except Exception as exc:
            raise EncoderError("local encoder inference failed") from exc
        norm = np.sqrt(np.square(vector).sum())
        if vector.shape != (_DIMENSIONS,) or not np.isfinite(norm) or norm == 0:
            raise EncoderError("invalid result from local encoder")
        return (vector / norm).astype("<f4").tobytes()

    def similarity(self, left: bytes, right: bytes) -> float:
        a = self.np.frombuffer(left, dtype="<f4").astype(self.np.float64)
        b = self.np.frombuffer(right, dtype="<f4")
        return round(float((a * b).sum().clip(-1, 1)), 6)


# Короткие запросы к архиву и вопросы используют две разные локальные модели.
# Чередование режимов не должно заново открывать ONNX на каждом вызове.
@lru_cache(maxsize=2)
def _loaded(path: Path, stamps: tuple) -> _Encoder:
    return _Encoder(path)


def load(directory: str | Path) -> _Encoder:
    path = Path(directory).expanduser().resolve()
    files = [path / "model.onnx", path / "tokenizer.json"]
    if not all(item.is_file() for item in files):
        raise EncoderError("--encoder-dir requires local model.onnx and tokenizer.json")
    stamps = tuple((st.st_size, st.st_mtime_ns, st.st_ino) for st in (f.stat() for f in files))
    return _loaded(path, stamps)


class _Representation:
    """Модель и способ представления задачи фиксируются на время одного чтения или reindex."""

    def __init__(self, directory: str | Path):
        self.encoder = load(directory)
        self.fingerprint = self.encoder.fingerprint
        policy = _policy(Path(directory), self.fingerprint)
        self.title_vector = policy.get("title_vector", False)
        self.minimum = policy.get("min_cosine")
        # Отдельный ключ защищает от смешивания режимов при смене настроек и публикации staged.
        self.cache_key = self.fingerprint + (":title" if self.title_vector else "")
        self.size = _VECTOR_BYTES * (2 if self.title_vector else 1)

    def floor(self, text: str) -> float:
        if self.minimum is not None:
            return self.minimum
        return 0.67 if re.search("[А-Яа-яЁё]", text) else 0.42

    def encode(self, packet: dict) -> bytes:
        vector = self.encoder.encode(_document(packet))
        if self.title_vector:
            vector += self.encoder.encode(packet["task"]["title"])
        return vector

    def score(self, query: bytes, vector: bytes) -> float:
        score = self.encoder.similarity(query, vector[:_VECTOR_BYTES])
        if self.title_vector:
            score = max(score, self.encoder.similarity(query, vector[_VECTOR_BYTES:]))
        return score


def _checksum(workspace: str, task_id: str, head: str, model: str, vector: bytes) -> str:
    return sha256(canonical([workspace, task_id, head, model]).encode() + vector).hexdigest()


def _has_cache(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='search_vectors'").fetchone())


def clear(conn: sqlite3.Connection, workspace: str) -> None:
    if _has_cache(conn):
        conn.execute("DELETE FROM search_vectors WHERE workspace=?", (workspace,))


def ensure_cache(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS search_vectors (
        workspace TEXT NOT NULL, task_id TEXT NOT NULL, head TEXT NOT NULL,
        model TEXT NOT NULL, vector BLOB NOT NULL, checksum TEXT NOT NULL,
        PRIMARY KEY(workspace, task_id))""")


class Writer:
    """Запись кэша только в явном reindex, вместе с лексическим индексом."""

    def __init__(self, conn: sqlite3.Connection, directory: str | Path, *, staged: bool = False):
        self.conn = conn
        self.representation = _Representation(directory)
        self.count = 0
        if staged:
            conn.execute("CREATE TEMP TABLE staged_vectors(workspace, task_id, head, model, vector, checksum)")
            self.insert = "INSERT INTO staged_vectors VALUES(?,?,?,?,?,?)"
        else:
            ensure_cache(conn)
            self.insert = "INSERT INTO search_vectors VALUES(?,?,?,?,?,?)"

    def add(self, packet: dict) -> None:
        task = packet["task"]
        if task.get("rule", {}).get("retired"):
            return
        row = (task["workspace"], task["id"], task["head"], self.representation.cache_key,
               self.representation.encode(packet))
        self.conn.execute(self.insert, (*row, _checksum(*row)))
        self.count += 1

    def report(self) -> dict:
        result = {"fingerprint": self.representation.fingerprint, "vectors": self.count}
        if self.representation.title_vector:
            result["title_vectors"] = self.count
        return result


def matches_profile(directory: str | Path, report: dict) -> bool:
    profile = _Representation(directory)
    return profile.fingerprint == report["fingerprint"] and profile.title_vector == ("title_vectors" in report)


class Similarities:
    def __init__(self, directory: str | Path, text: str, full_scan: bool):
        self.representation = _Representation(directory)
        self.vector = self.representation.encoder.encode(text)
        # Англоязычный MiniLM даёт завышенную близость для несвязанных русских
        # фраз. На кириллице консервативнее; основным остаётся поиск по словам.
        self.floor = self.representation.floor(text)
        self.info = {"format": _FORMAT, "fingerprint": self.representation.fingerprint, "dimensions": _DIMENSIONS,
                     "min_cosine": self.floor}
        if self.representation.title_vector:
            self.info["title_vector"] = True
        self.full_scan = full_scan
        self.uncached = 0
        self.hits: dict[str, float] | None = None

    def _filter(self, scores: dict[str, float]) -> dict[str, float]:
        # Общая лексика проекта может поднять фон у всех документов. Слабое
        # сходство, не выделяющееся из фона, не превращает их все в совпадения.
        threshold = self.floor
        if len(scores) >= 3:
            threshold = max(threshold, min(0.90, round(median(scores.values()) + 0.10, 6)))
        self.info["min_cosine"] = threshold
        self.hits = {key: value for key, value in scores.items() if value >= threshold}
        return self.hits

    def _check_limit(self, count: int) -> None:
        if not self.full_scan and count > _MAX_UNCACHED:
            raise EncoderError("too many missing or outdated embeddings; run --encoder-dir DIR reindex "
                               "or use --full-scan")

    def _encode(self, packet: dict) -> float:
        self.uncached += 1
        self._check_limit(self.uncached)
        return self.representation.score(self.vector, self.representation.encode(packet))

    def packet_score(self, packet: dict) -> float | None:
        if self.hits is not None:
            return self.hits.get(packet["task"]["id"])
        score = self._encode(packet)
        return score if score >= self.floor else None

    def from_packets(self, packets: Iterable[dict]) -> None:
        self._filter({p["task"]["id"]: self._encode(p) for p in packets
                      if not p["task"].get("rule", {}).get("retired")})

    def from_index(self, conn: sqlite3.Connection, workspace: str, read: Callable[[str], dict]) -> dict[str, float]:
        """При несовпадении head или модели старый вектор вообще не участвует."""
        scores = {}
        if _has_cache(conn):
            rows = conn.execute("""
                SELECT s.task_id, e.digest, v.vector, v.checksum FROM search_snapshots s
                JOIN events e ON e.seq=s.updated_seq AND e.workspace=s.workspace AND e.task_id=s.task_id
                LEFT JOIN search_vectors v ON v.workspace=s.workspace AND v.task_id=s.task_id
                    AND v.head=e.digest AND v.model=?
                WHERE s.workspace=? AND s.retired=0""", (self.representation.cache_key, workspace))
        else:
            rows = conn.execute("SELECT task_id, NULL, NULL, NULL FROM search_snapshots "
                                "WHERE workspace=? AND retired=0",
                                (workspace,))
        missing = []
        for key, head, vector, checksum in rows:
            if (isinstance(vector, bytes) and len(vector) == self.representation.size
                    and _checksum(workspace, key, head, self.representation.cache_key, vector) == checksum):
                scores[key] = self.representation.score(self.vector, vector)
            else:
                missing.append(key)
                self._check_limit(len(missing))
        for key in missing:
            scores[key] = self._encode(read(key))
        return self._filter(scores)
