"""Вход рабочего процесса: только локальный проект, путь запроса и публичный API."""
import inspect
import json
import sys
from pathlib import Path

from continuum_next import ConflictError, Store

DB = Path("state.sqlite3")
WATCH = Path("continuum.contracts.json")
SCOPE = dict(version="v1", conditions="local")


def connect(actor):
    return Store(DB, actor=actor, watch=WATCH, strict=True)


def write():
    targets = json.loads(Path("targets.json").read_bytes())
    if Path("continuum_next/contracts.py").is_file():
        from continuum_next.contracts import accept, preview
        doc = preview(Path.cwd(), targets, **SCOPE)
        if not doc["ready"] or DB.exists():
            return dict(preview=doc, status="not_ready")
        result = accept(Path.cwd(), targets, db_path=DB, digest=doc["digest"], **SCOPE)
        ids = result["tasks"]
        out = dict(preview=doc, tasks=ids)
    else:
        # Контроль 2.5/старт: ручное подтверждение базовой гарантии, watch целого файла.
        sources = [dict(kind="file", path=f, source=f, conditions="local")
                   for f in ["openapi.json"] + [row["module"] for row in targets]]
        WATCH.write_bytes(json.dumps(dict(workspace="lab", sources=sources)).encode())
        s = connect("operator")
        signals = s.watch.observe()
        obs = {x["source"]: x["observed"] for x in signals}
        ids = {}
        for row in targets:
            path = row["module"]
            task = s.create_task(row["id"] + ": " + path, "Check required nonnegative integer",
                                 "Inspect sources", version="v1")
            key = ids[row["id"]] = task["id"]
            claimed = s.claim_task(key, expected_revision=task["revision"])
            entries = []
            for cid, source, requires in [("schema", "openapi.json", []), ("client", path, ["schema"])]:
                entries.extend([
                    dict(kind="claim", id=cid, text=source + " required nonnegative integer", requires=requires),
                    dict(kind="evidence", id="obs." + cid, claim=cid, source=source,
                         stance="supports", conditions="local", project_version="v1",
                         text="Initial inspection", **obs[source])])
            s.checkpoint_task(key, "Check current sources before closing", "Projection recorded",
                              expected_revision=claimed["revision"], entries=entries)
        out = dict(tasks=ids, manual=True, signals=signals)
    s = connect("sanity")
    out["before"] = {name: s.context(task_id=key, for_use=True, **SCOPE) for name, key in ids.items()}
    return out


def read(query):
    s = connect("reader")
    kwargs = dict(for_use=True, **SCOPE)
    if "require_match" in inspect.signature(s.context).parameters:
        kwargs["require_match"] = True
    packet = s.context(query, **kwargs)
    out = dict(query=query, first=packet, signals=s.watch.observe())
    if hasattr(s, "next_step"):
        out["handover"] = s.next_step(query=query, max_bytes=2048, **SCOPE)
    if not packet["matches"]:
        return out
    top = packet["matches"][0]
    key = top["task_id"]
    out["prior"] = s.handoff(key, revision=top["revision"])["task"]
    claimed = s.claim_task(key, expected_revision=top["revision"])
    out["claim"] = claimed
    try:
        out["closed"] = s.finish_task(key, "Reviewed", conclusions=["client"], **SCOPE,
                                       expected_revision=claimed["revision"])
    except (ConflictError, ValueError) as err:
        out["refused"] = dict(type=type(err).__name__, reason=str(err))
    fresh = connect("verifier")
    out["after"] = fresh.get_task(key)
    out["at_prior"] = fresh.handoff(key, revision=top["revision"])["task"]
    out["post"] = fresh.context(task_id=key, for_use=True, **SCOPE)
    return out


if __name__ == "__main__":
    print(json.dumps(write() if len(sys.argv) == 1 else read(sys.argv[1]), ensure_ascii=False))
