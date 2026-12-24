"""Локальный программный читатель E4. На входе нет эталонов, ожидаемых действий или ID ответа."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter


def raw(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def write(store, documents, encode):
    sources = {}
    for doc in documents:
        key = store.create_task(**doc["task"])["id"]
        workspace = doc["task"]["workspace"]
        store.claim_task(key, workspace, expected_revision=1)
        store.checkpoint_task(key, "inspect proposal", "measurement", workspace,
                              expected_revision=2, entries=doc["entries"])
        sources[key] = doc["entries"][1]["source"]
    return dict(sources=sources, index=store.rebuild_index() if encode else None)


def search(store, mode, item, full_scan):
    from continuum_next import search_index

    query = item["query"]
    workspace = item["workspace"]
    target = dict(version=item["version"], conditions=item["conditions"], full_scan=full_scan)
    if mode.startswith("step"):
        page = store.next_step(workspace, query=query, case_sensitive=item["case_sensitive"], **target)
        # Отдельная диагностика top-5 на том же корпусе без watch и scoped reviews.
        with store._tx() as db:
            ids, _, _ = search_index.step_matches(
                db, workspace, lambda key: store._packet(db, workspace, key), query=query,
                version=item["version"], conditions=item["conditions"], signals=(),
                full_scan=full_scan, case_sensitive=item["case_sensitive"],
                encoder_dir=store.encoder_dir, refresh=set(), limit=5)
        if ids[:1] != ([page["task"]["task_id"]] if page["task"] else []):
            raise ValueError("first result differs from the step shortlist")
        claims = page["warnings"] + page["decisions"]
    else:
        args = dict(workspace=workspace, strict=True, for_use=True, max_bytes=24576, **target)
        if mode == "source":
            # Контроль: только буквальный адрес evidence.source, не слова и не вектор.
            with store._tx() as db:
                keys = search_index.source_candidates(db, workspace, query, full_scan=full_scan)
                hits = []
                for key in keys:
                    packet = store._packet(db, workspace, key)
                    if any(row["source"] == query for row in packet["evidence"]):
                        hits.append((packet["task"]["updated_seq"], key))
            ids = [key for _, key in sorted(hits, reverse=True)[:5]]
            claims = store.context(task_id=ids[0], limit=1, **args)["matches"][0]["claims"] if ids else []
        else:
            if mode == "strict":
                args["require_match"] = True
            matches = store.context(query=query, semantic=mode != "plain", limit=5, **args)["matches"]
            ids = [card["task_id"] for card in matches]
            claims = matches[0]["claims"] if matches else []
    claim = claims[0] if claims else {}
    return dict(ids=ids, action=claim.get("action"), text=claim.get("text"), reasons=claim.get("reasons", []))


def search_series(store, mode, inputs):
    for item in inputs:
        row = {}
        for full_scan, label in ((False, "indexed"), (True, "scan")):
            start = perf_counter()
            row[label] = search(store, mode, item, full_scan)
            row[label + "_ms"] = round((perf_counter() - start) * 1000, 3)
        yield row


def command():
    return [sys.executable, "-B", "-P", "-X", "utf8", "-m", "continuum_next", "--strict",
            "--db", "records.db", "--workspace", "lab", "--watch", "watch.json"]


@contextmanager
def mcp(traffic):
    """Реальный stdio. Измеряем байты обеих сторон вместе с LF, content и structuredContent."""
    with subprocess.Popen([*command(), "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def request(method, params, *, notify=False):
            message = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                message["id"] = len(traffic) + 1
            payload = raw(message) + b"\n"
            proc.stdin.write(payload)
            proc.stdin.flush()
            wire = b"" if notify else proc.stdout.readline()
            traffic.append(dict(method=params.get("name", method), request=len(payload), response=len(wire)))
            if notify:
                return
            response = json.loads(wire)
            if "error" in response or response["id"] != message["id"] or response["result"].get("isError"):
                raise ValueError(f"MCP failure: {str(response)[:400]}")
            return response["result"]

        try:
            request("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                                       clientInfo=dict(name="cn-e4", version="1")))
            request("notifications/initialized", {}, notify=True)
            yield lambda name, args: request("tools/call", dict(name="continuum_" + name,
                                                                 arguments=args))["structuredContent"]
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise


def local(store, interface, traffic):
    from continuum_next.compact import compact_context, expand_context

    def call(name, args):
        if interface == "cli":
            options = [name.replace("_", "-")]
            for key, value in args.items():
                if key == "query" or (name == "brief" and key == "task_id"):
                    options.append(value)
                elif value is True:
                    options.append("--" + key.replace("_", "-"))
                elif value is not False:
                    options.extend(["--task" if key == "task_id" else "--" + key.replace("_", "-"), str(value)])
            req = raw(options)
            reply = subprocess.check_output([*command(), "--json", *options], timeout=20)
            result = json.loads(reply)
        else:
            req = raw([name, args])
            options = dict(args)
            compact = options.pop("compact", False)
            result = getattr(store, name)(**options)
            if compact:
                packed = compact_context(result)
                if expand_context(json.loads(raw(packed))) != result:
                    raise ValueError("compact round trip lost data")
                result = packed
            reply = raw(result)
        traffic.append(dict(method=name, request=len(req), response=len(reply)))
        return result
    return call


def transfer(call, mode, target, cap, traffic):
    from continuum_next.compact import expand_context

    records, failures, sources = {}, {}, set()
    locator, first = None, None

    def receive(name, **args):
        nonlocal first
        page = call(name, args)
        traffic[-1]["json"] = len(raw(page))
        if traffic[-1]["json"] > args["max_bytes"]:
            raise ValueError("server exceeded declared byte budget")
        if name == "context":
            page = expand_context(page)
            card, = page["matches"]
            claims = card["claims"]
            for row in claims:
                sources.update(obs["source"] for obs in row["evidence"])
        else:
            claims = page["warnings"] + page["decisions"]
            failures.update({row["attempt"]: row["guidance"] for row in page["failures"]})
            for row in claims:
                basis = row.get("basis", [])
                sources.update(obs["source"] for obs in ([basis] if isinstance(basis, dict) else basis))
        for row in claims:
            key = row.get("id") or row["claim"]
            value = [row["action"], row.get("text")]
            if records.setdefault(key, value) != value:
                raise ValueError("inconsistent decision in continuation")
        if first is None and (mode != "brief" or name == "brief"):
            first = dict(records=len(claims), warnings=sum(r["action"] != "use" for r in claims),
                         failed=len(failures), response_bytes=traffic[-1]["json"])
        return page

    if mode == "next_step":
        args = dict(target, max_bytes=cap)
        while True:
            page = receive("next_step", **args)
            if page.get("resume"):
                if args["max_bytes"] == 24576:
                    raise ValueError("unreadable group")
                args.update(max_bytes=24576, cursor=page["resume"])
            elif page["next_page"]:
                args["cursor"] = page["next_page"]
            else:
                break
        locator = page["next_check"]["operation"]
    else:
        args = dict(target, max_bytes=cap, for_use=True, require_match=True, require_origin=True,
                    semantic=True, limit=1, compact=mode == "compact_context", fit_compact=mode == "fit_compact")
        card, = receive("context", **args)["matches"]
        key = card["task_id"]
        # context скрывает неудачные попытки. brief с найденным ID может сразу
        # восполнить и отсутствующие выводы. Не запрашиваем их ещё раз заранее.
        args = dict(task_id=key, version=target["version"], conditions=target["conditions"],
                    max_bytes=cap, require_origin=True)
        page = receive("brief", **args)
        if page["omitted"]["failures"] or len(records) < len(card["claims"]) + card["omitted_claims"]:
            args.update(max_bytes=24576)
            page = receive("brief", **args)
        locator = page["next_check"]["operation"]
    return dict(first=first, records=records, sources=sorted(sources), failures=failures, operation=locator)


def read_note(target, traffic):
    note = Path("note.json").read_bytes()
    data = json.loads(note)
    path = data["source"]
    if path != target["query"]:
        raise ValueError("unmatched note")
    current = Path("fixture").read_bytes()
    traffic.append(dict(method="read_note", request=len(raw(target)), response=len(note), json=len(note)))
    traffic.append(dict(method="sha256", request=len(raw(path)), response=len(current)))
    valid = (sha256(current).hexdigest() == data["sha256"]
             and all(target[k] == data[k] for k in ("version", "conditions")))
    records = {key: ["use", text] if valid else ["recheck", None] for key, text in data["claims"].items()}
    return dict(records=records, sources=[path], failures=data["failures"],
                operation=data["proposal"] if valid else data["on_change"],
                first=dict(records=len(records), warnings=0 if valid else len(records),
                           failed=len(data["failures"]), response_bytes=len(note)))


def run(req):
    traffic = []
    if req["stage"] == "note":
        return dict(traffic=traffic, **read_note(req["target"], traffic))

    from continuum_next import Store

    if req["stage"] == "write":
        store = Store("records.db", actor="writer", encoder_dir=req.get("encoder"))
        return write(store, req["documents"], bool(req.get("encoder")))
    if req["stage"] == "search":
        store = Store("records.db", actor="reader", create=False, strict=True, encoder_dir=req.get("encoder"))
        return list(search_series(store, req["mode"], req["inputs"]))
    args = req["mode"], req["target"], req["cap"], traffic
    if req["interface"] == "mcp":
        with mcp(traffic) as call:
            return dict(traffic=traffic, **transfer(call, *args))
    store = Store("records.db", create=False, strict=True, watch="watch.json") if req["interface"] == "python" else None
    return dict(traffic=traffic, **transfer(local(store, req["interface"], traffic), *args))


if __name__ == "__main__":
    sys.stdout.buffer.write(raw(run(json.loads(sys.stdin.buffer.read()))))
