"""Читатель видит только запросы, схему сервера и ответы текущего сеанса."""

import json

from fixtures import CAP, raw
from stdio import Rejected


def budgets(schema):
    if "max_bytes" not in schema:
        return [CAP]
    limits = schema["max_bytes"]
    return sorted({n for n in (limits["minimum"], 4096, 8192, 12288, CAP)
                   if limits["minimum"] <= n <= limits["maximum"]})


def combinations(query, schemas):
    tool = query["tool"]
    schema = schemas.get(tool, {})
    if tool == "select":
        yield "default", CAP
        if "evidence_mode" in schema:
            yield "refs", CAP
        if "page" in schema:
            for budget in ([CAP] if query["family"] == "overflow" else budgets(schema)):
                yield "paged", budget
                if "evidence_ids" in schemas["handoff"]:
                    yield "addressed", budget
        return
    if tool == "handoff":
        yield "default", CAP
        if "evidence_ids" in schema:
            for budget in budgets(schema):
                yield "addressed", budget
        return
    if tool == "continuation" and query["family"] == "budget":
        schema = schemas["select"]
    for budget in budgets(schema):
        yield "default", budget
        if tool in ("context", "recall"):
            for option in ("evidence_mode", "fit_compact", "share_sources"):
                if option in schema:
                    yield "refs" if option == "evidence_mode" else option, budget
        if tool == "rule_trace" and "revision" in schema:
            yield "pinned", budget


def pinned(address):
    args = dict(task_id=address["task_id"], revision=address["revision"])
    digest = address.get("watch", {}).get("digest") or address.get("watch_digest")
    if digest:
        args["watch_digest"] = digest
    return args


def history(call, address, needed=None):
    """Получаем каждую страницу истории один раз, включая общих предков."""
    args = pinned(address)
    found = {}
    while True:
        page = call("handoff", args)
        task = page["task"]
        if (task["id"], task["revision"], task["head"]) != (
                address["task_id"], address["revision"], address["head"]):
            raise ValueError("handoff snapshot mismatch")
        if "watch_digest" in args and page["watch"]["digest"] != args["watch_digest"]:
            raise ValueError("handoff watch mismatch")
        for item in page["evidence"]:
            key = (item["claim"], item["id"])
            if key in found:
                raise ValueError("duplicate observation")
            found[key] = item
        offset = page.get("next_offset")
        if offset is None or needed and needed <= found.keys():
            return found
        if offset <= args.get("offset", 0):
            raise ValueError("handoff has no progress")
        args = dict(args, offset=offset)


def paged(call, tool, args, links):
    """Склеиваем только целые записи одного снимка с непрерывными смещениями."""
    selection = tool == "select"
    groups = ("included", "excluded", "basis") if selection else ("evidence",)
    schema = "continuum.selection-page/1" if selection else "continuum.evidence-page/1"
    records = {group: [] for group in groups}
    fixed = None
    partial = ""
    index = 0
    cursor = "first"
    while True:
        page = call(tool, dict(args, page=cursor))
        if (page["schema"] != schema or page["offset"] != index or not page["snapshot"]
                or page["task_id"] != args["task_id"] or page["live"] is not args.get("live", True)):
            raise ValueError("unexpected page binding")
        if selection and page["evidence_mode"] != args.get("evidence_mode", "full"):
            raise ValueError("changed evidence mode")
        header = {k: v for k, v in page.items() if k not in (*groups, "offset", "next_page", "complete", "fragment")}
        if fixed is None:
            fixed = header
        elif fixed != header:
            raise ValueError("changed page snapshot or decision")
        finished = page["next_page"] is None
        complete = finished and cursor == "first" and page.get("evidence_mode") != "refs"
        if page["complete"] is not complete:
            raise ValueError("incorrect completeness flag")
        if "fragment" in page:
            fragment = page["fragment"]
            if (any(page[g] for g in groups) or not fragment["json"] or fragment["offset"] != len(partial)
                    or fragment["group"] not in groups):
                raise ValueError("invalid fragment offset or group")
            identity = (fragment["group"], fragment["id"])
            if not partial:
                pending = identity
            elif identity != pending:
                raise ValueError("changed fragment identity")
            partial += fragment["json"]
            if fragment["end"]:
                row = json.loads(partial)
                if row["id"] != fragment["id"] or raw(row).decode() != partial:
                    raise ValueError("noncanonical or misaddressed fragment")
                records[fragment["group"]].append(row)
                index += 1
                partial = ""
        else:
            if partial or not any(page[g] for g in groups):
                raise ValueError("incomplete fragment or empty page")
            for group in groups:
                records[group].extend(page[group])
                index += len(page[group])
        if finished:
            if partial:
                raise ValueError("unfinished fragment")
            for key in ("schema", "live"):
                del fixed[key]
            return dict(fixed, **records)
        cursor = page["next_page"]
        if not cursor:
            raise ValueError("empty continuation")
        if selection:
            links.setdefault("next", (tool, dict(args, page=cursor)))


def addressed(call, address, pending, selection=None):
    """Сохраняем одну ссылку на доказательство даже при нескольких ветвях DAG."""
    args = dict(task_id=address["task_id"], revision=address["revision"], head=address["head"],
                live=selection is not None)
    if selection is not None:
        args.update(pinned(address), snapshot=address["snapshot"])
        for key in ("claim_ids", "joint", "version", "conditions", "strict", "require_origin", "review_scope"):
            if key in selection:
                args[key] = selection[key]
    ids = [obs for claim, obs in pending]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate observation ID")
    found = {}
    for start in range(0, len(ids), 16):
        batch = ids[start:start + 16]
        result = paged(call, "handoff", dict(args, evidence_ids=batch), {})
        if any(result.get(key) != args[key] for key in ("revision", "head", "snapshot") if key in args):
            raise ValueError("wrong quote snapshot")
        if sorted(item["id"] for item in result["evidence"]) != sorted(batch):
            raise ValueError("unexpected or incomplete quote batch")
        for item in result["evidence"]:
            key = item["claim"], item["id"]
            if key not in pending or key in found or set(item) != {"claim", "id", "text"}:
                raise ValueError("wrong quote owner or duplicate")
            found[key] = item
    return found


def restore(call, address, rows, selection=None):
    pending = {}
    for row in rows:
        for item in row.get("evidence", []):
            if item.get("text_omitted"):
                key = (row["id"], item["id"])
                if key in pending or "text" in item:
                    raise ValueError("duplicate or inconsistent reference")
                pending[key] = item
    if pending:
        if selection is None:
            found = history(call, address, set(pending))
        else:
            found = addressed(call, address, pending, selection)
        for key, item in pending.items():
            source = found[key]
            fields = ("source", "version", "conditions", "revision")
            if selection is None and any(item[k] != source.get(k) for k in fields if k in item):
                raise ValueError("observation metadata mismatch")
            del item["text_omitted"]
            item["text"] = source["text"]


def select(call, args, schema, links, mode):
    if mode in ("paged", "addressed"):
        args["evidence_mode"] = "refs" if mode == "addressed" else "full"
        result = paged(call, "select", args, links)
    else:
        try:
            result = call("select", args)
        except Rejected as exc:
            if mode != "default" or not any(word in str(exc).lower() for word in ("refs", "large", "budget", "bytes")):
                raise
            if "page" in schema:
                result = paged(call, "select", args, links)
            elif "evidence_mode" in schema:
                args = dict(args, evidence_mode="refs")
                result = call("select", args)
            else:
                raise
    links["pin"] = pinned(result) | dict(head=result["head"])
    if args.get("evidence_mode") == "refs":
        if result.get("evidence_mode") != "refs" or any(
                obs.get("text_omitted") is not True or "text" in obs
                for claim in result["included"] + result["basis"] for obs in claim["evidence"]):
            raise ValueError("unmarked reference or unexpected quote")
        links["observations"] = {(row["id"], item["id"]): {k: v for k, v in item.items() if k != "text_omitted"}
                                 for row in result["included"] + result["basis"] for item in row["evidence"]}
    result.pop("evidence_mode", None)
    restore(call, result, result["included"] + result["basis"], args if mode == "addressed" else None)
    result.pop("snapshot", None)
    return result


def cards(call, tool, args, links, expand_context):
    matches = []
    while True:
        packet = call(tool, args)
        page = expand_context(packet.get("current", packet))
        if (page["version"], page["conditions"]) != (args["version"], args["conditions"]):
            raise ValueError("changed target")
        for card in page["matches"]:
            if page.get("watch_digest"):
                card["watch_digest"] = page["watch_digest"]
            restore(call, card, card["claims"])
            matches.append(card)
        if not page.get("next_page"):
            return dict(matches=matches)
        if not page["matches"]:
            raise ValueError("empty continuation")
        args = dict(args, page=page["next_page"])
        links.setdefault("next", (tool, args))


def trace(call, args):
    packet = call("rule_trace", args)
    while packet.get("next_offset") is not None:
        offset = packet["next_offset"]
        if offset != len(packet["steps"]):
            raise ValueError("inconsistent trace offset")
        tail = call("rule_trace", dict(args, offset=offset, digest=packet["digest"]))
        if tail["digest"] != packet["digest"] or not tail["steps"]:
            raise ValueError("trace continuation mismatch")
        packet["steps"].extend(tail["steps"])
        packet["next_offset"] = tail["next_offset"]
    if len(packet["steps"]) != packet.pop("total_steps"):
        raise ValueError("missing trace step")
    packet.pop("digest")
    packet.pop("next_offset")
    return packet


def overview(call, tool, args):
    packet = call(tool, args)
    while packet.get("next_page"):
        tail = call(tool, dict(args, cursor=packet["next_page"]))
        if tail["task"] != packet["task"]:
            raise ValueError("next_step snapshot mismatch")
        for field in ("decisions", "warnings", "failures"):
            packet[field].extend(tail[field])
        packet["next_page"] = tail.get("next_page")
    if tool == "brief":
        address = (packet.get("proposed") or {}).get("handoff")
    else:
        address = packet.get("task")
    if address:
        reply = call("handoff", pinned(address))
        result = dict(packet=packet, handoff=reply["task"])
        if packet.get("omitted", {}).get("decisions") and "context" in packet.get("read_more", ""):
            context = call("context", dict(task_id=address["task_id"], limit=1, version=args["version"],
                                          conditions=args["conditions"], strict=True, for_use=True))
            card, = context["matches"]
            if (card["task_id"], card["revision"], card["head"]) != (
                    address["task_id"], address["revision"], reply["task"]["head"]):
                raise ValueError("brief/context snapshot mismatch")
            result["additional"] = card["claims"]
        return result
    return dict(packet=packet)


def archived(call, args, expand_context):
    result = call("recall", args)
    item, = result["history"]
    text = ""
    while True:
        page = call("archive_show", dict(wing=item["wing"], task_id=item["task_id"], offset=len(text)))
        if any(page[key] != item[key] for key in ("wing", "task_id", "usable", "action")):
            raise ValueError("archive link mismatch")
        if page["offset"] != len(text) or not page["text"]:
            raise ValueError("archive has no progress")
        text += page["text"]
        if page["next_offset"] is None:
            return dict(history=item, current=expand_context(result["current"])["matches"], text=text)
        if page["next_offset"] != len(text):
            raise ValueError("archive gap")


def read(client, query, mode, budget, state):
    seen = set()

    def call(tool, args):
        bounded = (tool != "select" or "page" in args) and (tool != "handoff" or "evidence_ids" in args)
        if bounded and "max_bytes" in client.schemas[tool]:
            args = dict(args, max_bytes=max(budget, client.schemas[tool]["max_bytes"]["minimum"]))
        signature = raw([tool, args])
        if signature in seen:
            raise ValueError("repeated page")
        seen.add(signature)
        return client.call(tool, args)

    tool = query["tool"]
    args = dict(query["args"])
    if mode == "refs":
        args["evidence_mode"] = "refs"
    elif mode in ("fit_compact", "share_sources"):
        args[mode] = True
    links = {}
    state[query["sample"], mode, budget] = links
    if tool == "select":
        return select(call, args, client.schemas[tool], links, mode)
    if tool == "handoff":
        predecessor = args["predecessor"]
        previous = state.get((predecessor, "refs", CAP), {})
        address = previous.get("pin") or state[predecessor, "default", CAP]["pin"]
        if mode == "addressed":
            pending = previous["observations"]
            quotes = addressed(call, address, pending)
            observations = {key: dict(pending[key], **quote) for key, quote in quotes.items()}
        else:
            observations = history(call, address)
        return dict(address=address, observations=list(observations.values()))
    if tool == "continuation":
        predecessor = args["predecessor"]
        continuation = next((state[predecessor, prior, budget]["next"]
                             for prior in ("paged", "refs", "default")
                             if "next" in state.get((predecessor, prior, budget), {})), None)
        if not continuation:
            return dict(unsupported="no continuation")
        try:
            response = call(*continuation)
        except Rejected as exc:
            return dict(restart=str(exc))
        return dict(stale_page=response)
    if tool == "rule_trace":
        if mode == "pinned":
            first = call(tool, args)
            args["revision"] = first["steps"][0]["current_revision"]
        return trace(call, args)
    if tool in ("brief", "next_step"):
        return overview(call, tool, args)
    if query["family"] == "archive":
        return archived(call, args, client.expand_context)
    return cards(call, tool, args, links, client.expand_context)
