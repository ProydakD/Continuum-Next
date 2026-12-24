"""R4: только локальный поиск в публичном LongMemEval. Без модели, выгрузки текста и ответов."""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from hashlib import sha256
from pathlib import Path
from urllib.request import Request, urlopen

from .sandbox import digest, ms, packed

REVISION = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
SOURCE = "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/" + REVISION
FILES = {
    "Oracle": ("oracle", 15388478, "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c"),
    "S": ("s_cleaned", 277383467, "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"),
    "M": ("m_cleaned", 2737100077, "9d79e5524794a2e6900a3aa9cb7d9152c5a3e8319c9a87c25494ba1eacee495f"),
}


def long_view(record):
    sessions = []
    for date, turns in zip(record["haystack_dates"], record["haystack_sessions"], strict=True):
        clean = [{"role": t["role"], "content": t["content"]} for t in turns]
        sessions.append(dict(time=date, turns=clean))
    return dict(question=record["question"], time=record["question_date"], sessions=sessions)


def locomo_view(record, question):
    """Текстовый режим, только для разрешённых входов; не официальный мультимодальный протокол."""
    conversation = record["conversation"]
    sessions = []
    for i in sorted(int(k.split("_")[1]) for k in conversation if re.fullmatch("session_[0-9]+", k)):
        turns = [{"role": t["speaker"], "content": t["text"]} for t in conversation[f"session_{i}"]]
        sessions.append(dict(time=conversation[f"session_{i}_date_time"], turns=turns))
    return dict(question=question["question"], sessions=sessions)


def rank(view):
    """Узкий лексический контроль: редкость в данном диалоге, не календарное рассуждение."""
    ignore = {"what", "where", "when", "which", "from", "with", "have", "that", "were", "this", "about"}
    words = sorted(set(re.findall("[a-z0-9]{4,}", view["question"].lower())) - ignore)
    present = []
    for session in view["sessions"]:
        text = " ".join(turn["content"] for turn in session["turns"]).lower()
        present.append([word for word in words if word in text])
    frequency = Counter(word for hits in present for word in hits)
    scores = [sum(1 / frequency[w] for w in hits) for hits in present]
    return sorted((i for i in range(len(scores)) if scores[i]), key=lambda i: -scores[i])


def observed(record):
    ranking = rank(long_view(record))
    # Ни ID, ни признак abstention не пересекают границу rank().
    abstention = "abs" in record["question_id"]
    result = dict(category=record["question_type"], sessions=len(record["haystack_sessions"]),
                  abstention=abstention, returned=bool(ranking))
    if not abstention:
        labels = set(record["answer_session_ids"])
        if not labels:
            raise ValueError("unscorable record")
        for k in (1, 5):
            hits = {record["haystack_session_ids"][i] for i in ranking[:k]}
            result[f"hit{k}"] = bool(labels & hits)
            result[f"all{k}"] = labels <= hits
    return result


def stream(chunks):
    """Потоковый декодер конкретного формата авторов, не загружает весь M в память."""
    pending = b""
    for chunk in chunks:
        parts = (pending + chunk).split(b"\n    },\n")
        pending = parts.pop()
        for row in parts:
            yield json.loads(row.removeprefix(b"[") + b"}")
        if len(pending) > (32 << 20):
            raise ValueError("unexpected record size or formatting")
    tail = pending.removeprefix(b"[").rstrip()
    if not tail.endswith(b"]"):
        raise ValueError("incomplete final record")
    yield json.loads(tail[:-1])


def download(split, log, local=None):
    filename, total, expected = FILES[split]
    hasher = sha256()
    block = 48 << 20
    for start in range(0, total, block):
        end = min(start + block, total) - 1
        length = end - start + 1
        if local:
            with local.open("rb") as file:
                file.seek(start)
                chunk = file.read(length)
        else:
            req = Request(f"{SOURCE}/longmemeval_{filename}.json",
                          headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"})
            with urlopen(req, timeout=100) as response:
                if response.status != 206 or response.headers["Content-Range"] != f"bytes {start}-{end}/{total}":
                    raise ValueError(f"{split} range unavailable at {start}")
                chunk = response.read(length)
        if len(chunk) != length:
            raise ValueError("truncated chunk")
        log.append(dict(first=start, last=end, sha256=digest(chunk)))
        hasher.update(chunk)
        yield chunk
    if hasher.hexdigest() != expected:
        raise ValueError("official LFS digest mismatch")


def summary(rows):
    groups = {}
    for key in ("total", *sorted(set(r["category"] for r in rows))):
        group = [r for r in rows if key == "total" or r["category"] == key]
        groups[key] = dict(rows=len(group), sessions=sum(r["sessions"] for r in group),
                           marked_abs=sum(r["abstention"] for r in group),
                           returned_on_abs=sum(r["abstention"] and r["returned"] for r in group),
                           **{name: sum(r.get(name, False) for r in group)
                              for name in ("hit1", "hit5", "all1", "all5")})
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--split", choices=FILES, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--download", action="store_true")
    source.add_argument("--file", type=Path)
    cfg = parser.parse_args()
    base = dict(split=cfg.split, kind="retrieval diagnostic, NOT official QA", revision=REVISION, license="MIT",
                expected=FILES[cfg.split], adapter=digest(Path(__file__).read_bytes()), rows=[], ranges=[],
                complete=False, model_calls=0, usd=0, tokens=0)
    started = time.perf_counter()
    with cfg.out.open("xb") as file:
        try:
            for record in stream(download(cfg.split, base["ranges"], cfg.file)):
                base["rows"].append(observed(record))
            if len(base["rows"]) != 500:
                raise ValueError("not 500")
            base["complete"] = True
        except Exception as exc:
            base["error"] = type(exc).__name__
            raise
        finally:
            base["elapsed_ms"] = ms(started)
            base["summary"] = summary(base["rows"])
            file.write(packed(base) + b"\n")
    print(cfg.split, base["summary"]["total"])


if __name__ == "__main__":
    main()
