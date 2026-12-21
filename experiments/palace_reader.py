"""Дочерний процесс сравнительного опыта. Только синтетика и новый временный профиль."""
from __future__ import annotations

import json
import os
import sys
import time
from importlib.metadata import version
from pathlib import Path


def offline(event, _):
    if event == "socket.connect":
        raise RuntimeError("comparison retrieval is offline")


def measured(start: int) -> float:
    return round((time.perf_counter_ns() - start) / 1e6, 3)


def main():
    root = Path.cwd().resolve()
    palace = root / "palace"
    if (root != Path.home().resolve() or palace.exists()
            or os.environ.get("MEMPALACE_PALACE_PATH") != str(palace) or not sys.flags.isolated):
        raise SystemExit("use the comparison launcher and a new isolated temporary directory")
    sys.addaudithook(offline)
    from mempalace.backends.registry import reset_backends
    from mempalace.palace import get_collection
    from mempalace.searcher import search_memories

    request = json.load(sys.stdin)
    started = time.perf_counter_ns()
    name = "mempalace_drawers"
    collection = get_collection(str(palace), collection_name=name, create=True, backend="chroma")
    notes = request["notes"]
    collection.add(ids=[n["id"] for n in notes], documents=[n["text"] for n in notes],
                   metadatas=[dict(wing="demo", room=n["room"], source_file=n["id"], filed_at="2026-01-01")
                              for n in notes])
    if collection.count() != len(notes):
        raise ValueError("unexpected drawer count")
    result = {"backend": "chroma", "mempalace": version("mempalace"), "chromadb": version("chromadb"),
              "strategy": "union", "write_ms": measured(started), "rows": {}}
    for key, query in request["queries"].items():
        started = time.perf_counter_ns()
        response = search_memories(query, str(palace), wing="demo", n_results=request["limit"],
                                   candidate_strategy="union", collection_name=name)
        elapsed = measured(started)
        if "error" in response:
            raise RuntimeError("isolated MemPalace retrieval failed")
        ids = []
        for hit in response["results"]:
            if hit["wing"] != "demo":
                raise ValueError("cross-project result")
            ids.append(hit["source_file"])
        result["rows"][key] = {"ids": ids, "read_ms": elapsed}
    reset_backends()
    (root / "results.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
