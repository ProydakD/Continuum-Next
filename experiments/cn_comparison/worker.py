"""Копируется в чистую песочницу. Ввод — только текущее событие и доступная история."""
from __future__ import annotations

import json
import os
import re
import sys
from hashlib import sha256
from pathlib import Path


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fragment(path, field):
    # Контроль только для прямой проекции и локальной плоской схемы без ссылок.
    root = json.loads(path.read_bytes())
    schema = root["paths"]["/orders"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    if schema["type"] != "object" or set(schema) - {"type", "properties", "required"}:
        raise ValueError("unsupported schema")
    current = schema["properties"][field]
    if set(current) - {"type", "minimum"}:
        raise ValueError("unsupported keywords")
    return [current, field in schema["required"]]


def note_adapter(req):
    module = Path(req["module"])
    contract = Path("openapi.json")
    note = Path("MEMORY.md")
    evidence = Path("verification.json")
    arm = req["arm"]
    if arm == "B0":
        return {}
    if req["stage"] == "write":
        note.write_text(req["note"], encoding="utf-8", newline="\n")
        if arm != "B1":
            saved = dict(module=digest(module), contract=digest(contract))
            if arm == "B2-fragment":
                match = re.fullmatch(r"export function read\(row\) \{ return row\.(\w+); \}\s*",
                                     module.read_text(encoding="utf-8"))
                if not match:
                    raise ValueError("unsupported projection")
                saved["field"] = match[1]
                saved["fragment"] = fragment(contract, saved["field"])
            evidence.write_bytes(json.dumps(saved).encode())
        return {"stored": True}
    result = {"note": note.read_text(encoding="utf-8")}
    if arm != "B1":
        previous = json.loads(evidence.read_bytes())
        equal = previous["contract"] == digest(contract)
        if arm == "B2-fragment":
            try:
                equal = previous["fragment"] == fragment(contract, previous["field"])
            except (KeyError, ValueError, TypeError):
                equal = False
        result.update(blocked=not equal or previous["module"] != digest(module),
                      rule="Recheck before reuse on mismatch; compare " +
                           ("field and required flag" if "field" in previous else "entire spec") +
                           " and client SHA-256.")
    return result


def palace(req):
    from importlib.metadata import version
    import onnxruntime as ort
    from mempalace.backends.registry import reset_backends
    from mempalace.palace import get_collection
    from mempalace.searcher import search_memories

    if version("mempalace") != "3.12.0" or version("chromadb") != "1.5.9":
        raise RuntimeError("unapproved MemPalace/Chroma version")
    path = os.environ["MEMPALACE_PALACE_PATH"]
    name = "mempalace_drawers"
    count = {"encoder_calls": 0, "encoder_tokens": 0}
    original = ort.InferenceSession.run

    def measured(session, output_names, input_feed, *args, **kwargs):
        count["encoder_calls"] += 1
        count["encoder_tokens"] += int(input_feed["attention_mask"].sum())
        return original(session, output_names, input_feed, *args, **kwargs)

    ort.InferenceSession.run = measured
    try:
        if req["stage"] == "write":
            collection = get_collection(path, collection_name=name, create=True, backend="chroma")
            collection.add(ids=["contract"], documents=[req["note"]], metadatas=[
                dict(wing="orders", room="client", source_file=req["module"], filed_at="2026-01-01")
            ])
            if collection.count() != 1:
                raise RuntimeError("unexpected drawer count")
            return {"stored": True, **count}
        response = search_memories(req["module"], path, wing="orders", since="2026-01-01",
                                   n_results=5, candidate_strategy="union", collection_name=name)
        if "error" in response:
            raise RuntimeError("MemPalace: " + str(response["error"]))
        if any(hit["wing"] != "orders" for hit in response["results"]):
            raise RuntimeError("cross-profile result")
        return {"results": [hit["text"] for hit in response["results"]], **count}
    finally:
        reset_backends()


def hindsight(req):
    """Только отдельный локальный стенд с внешним учётом всех затрат и без ключей клиента."""
    from importlib.metadata import version
    from hindsight_client import Hindsight

    if version("hindsight-client") != "1.4.1":
        raise RuntimeError("Hindsight client mismatch")
    bank = req["bank"]
    if not re.fullmatch("cn-dev-[0-9a-f]{32}", bank):
        raise ValueError("isolated bank required")
    client = Hindsight(base_url=f"http://127.0.0.1:{int(req['port'])}", timeout=45)
    try:
        if req["stage"] == "write":
            client.create_bank(bank_id=bank, name=bank)
            receipt = client.retain(bank_id=bank, content=req["note"], document_id="orders",
                                    context="Current client guarantee", retain_async=False)
            return {"stored": receipt.success}
        query = "What does " + req["module"] + " guarantee? When must we recheck?"
        records = client.recall(bank_id=bank, query=query, max_tokens=1024)
        summary = client.reflect(bank_id=bank, query=query, budget="low", max_tokens=512)
        return dict(results=[hit.text for hit in records.results], summary=summary.text)
    finally:
        client.close()


def register_legacy(writer, req):
    from continuum_next.suggestions import suggest

    module = req["module"]
    key = writer.create_task("Check " + module, "Review client guarantee in " + module,
                             "Verify client and contract before reuse", version="v1")["id"]
    writer.claim_task(key, expected_revision=1)
    writer.checkpoint_task(key, "Review", "Prior measurement saved", expected_revision=2, entries=[
        dict(kind="claim", id="schema", text=req["observation"]),
        dict(kind="evidence", id="spec", claim="schema", stance="supports", text="Original contract",
             source="openapi.json", conditions="local", sha256=digest(Path("openapi.json"))),
        dict(kind="claim", id="client", text=req["note"], requires=["schema"]),
        dict(kind="evidence", id="binding", claim="client", stance="supports", text="Original reader",
             source=module, conditions="local", sha256=digest(Path(module))),
    ])
    sources = [dict(kind="file", path=p, source=p, conditions="local") for p in (module, "openapi.json")]
    Path("watch.json").write_bytes(json.dumps(dict(workspace="lab", sources=sources)).encode())
    preview = suggest(writer, key, [dict(source="openapi.json", conditions="local",
                                          sha256=digest(Path("openapi.json")), check="contract",
                                          claim="schema", actual=True, expected=True)])
    return {"suggestions": len(preview["candidates"]), "skipped": preview["skipped"]}


def next_adapter(req):
    sys.path.insert(0, str(Path("lib").resolve()))
    import continuum_next as cn

    options = dict(version="v1", conditions="local")
    db = Path("test.db").resolve()
    auto = req["arm"] == "B7"
    if req["stage"] == "write":
        if auto:
            from continuum_next.contracts import preview, accept
            targets = [{"id": "reader", "module": req["module"], "export": "read",
                        "argument": 0, "input": "GET /orders 200 application/json"}]
            params = dict(workspace="lab", contract="openapi.json", **options)
            proposal = preview(Path.cwd(), targets, **params)
            saved = accept(Path.cwd(), targets, db_path=db, digest=proposal["digest"], **params)
            if not saved["tasks"].get("reader"):
                raise RuntimeError("no accepted projection")
        else:
            return {"stored": True, **register_legacy(cn.Store(db, actor="author", strict=True), req)}
        return {"stored": True}
    watch = Path("continuum.contracts.json" if auto else "watch.json").resolve()
    reader = cn.Store(db, actor="reviewer", strict=True, watch=watch)
    if req["stage"] == "finish":
        key = req["task_id"]
        revision = reader.handoff(key)["task"]["revision"]
        reader.claim_task(key, expected_revision=revision)
        try:
            reader.finish_task(key, "Client verified", expected_revision=revision + 1,
                               conclusions=["client"], **options)
        except cn.ConflictError as exc:
            return dict(recorded=False, reason=str(exc))
        task = reader.handoff(key)["task"]
        return dict(recorded=task["status"] == "done" and "client" in task["conclusions"])
    card = reader.context(query=req["module"], for_use=True, **options)["matches"][0]
    key = card["task_id"]
    claims = card["claims"]
    client = next(c for c in claims if c["id"] == "client")
    view = {"claims": claims, "next_step": card.get("next_step")}
    if auto:
        from experiments.cn_experience import advise
        step = reader.next_step(query=req["module"], max_bytes=4096, **options)
        if step["task"]["task_id"] != key:
            raise RuntimeError("inconsistent next step")
        view = {k: step.get(k) for k in ("decisions", "warnings", "next_check")}
        recommendation = advise(reader.handoff(key), **options,
                                recheck_plan=reader.recheck_plan(strict=True, max_checks=2, **options))
        view["strategy"] = {k: recommendation.get(k) for k in ("action", "reason", "recommended")}
    return dict(view=view, blocked=client["action"] != "use", task_id=key)


if __name__ == "__main__":
    if not sys.flags.isolated or Path.cwd().resolve() != Path.home().resolve():
        raise SystemExit("use isolated launcher")
    request = json.load(sys.stdin)
    arm = request["arm"]

    def offline(event, args):
        if event == "socket.connect" and not (
            arm == "B4" and args[1] == ("127.0.0.1", request["port"])
        ):
            raise RuntimeError("network disabled")

    sys.addaudithook(offline)
    if arm == "B3":
        result = palace(request)
    elif arm == "B4":
        result = hindsight(request)
    elif arm in {"B6", "START", "B7", "B7-off"}:
        result = next_adapter(request)
    else:
        result = note_adapter(request)
    print(json.dumps(result, allow_nan=False))
