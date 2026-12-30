"""Читатель видит только запросы, схему сервера и ответы текущего сеанса."""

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
    modes = ["default"]
    if tool in ("select", "context", "recall") and "evidence_mode" in schema:
        modes.append("refs")
    if tool == "context":
        modes.append("fit_compact")
    for mode in modes:
        for budget in budgets(schema):
            yield mode, budget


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


def restore(call, address, rows):
    pending = {}
    for row in rows:
        for item in row.get("evidence", []):
            if item.get("text_omitted"):
                key = (row["id"], item["id"])
                if key in pending or "text" in item:
                    raise ValueError("duplicate or inconsistent reference")
                pending[key] = item
    if pending:
        found = history(call, address, set(pending))
        for key, item in pending.items():
            source = found[key]
            if any(item[k] != source.get(k) for k in ("source", "version", "conditions", "revision") if k in item):
                raise ValueError("observation metadata mismatch")
            del item["text_omitted"]
            item["text"] = source["text"]


def select(call, args, schema, links):
    try:
        result = call("select", args)
    except Rejected as exc:
        if ("evidence_mode" in args or "evidence_mode" not in schema
                or not any(word in str(exc).lower() for word in ("refs", "large", "budget", "bytes"))):
            raise
        args = dict(args, evidence_mode="refs")
        result = call("select", args)
    links["pin"] = pinned(result) | dict(head=result["head"])
    if args.get("evidence_mode") == "refs":
        if result.get("evidence_mode") != "refs" or any(
                obs.get("text_omitted") is not True or "text" in obs
                for claim in result["included"] + result["basis"] for obs in claim["evidence"]):
            raise ValueError("unmarked reference or unexpected quote")
    result.pop("evidence_mode", None)
    restore(call, result, result["included"] + result["basis"])
    return result


def cards(call, tool, args, links):
    from continuum_next.compact import expand_context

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


def archived(call, args):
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
            return dict(history=item, current=result["current"]["matches"], text=text)
        if page["next_offset"] != len(text):
            raise ValueError("archive gap")


def read(client, query, mode, budget, state):
    seen = set()

    def call(tool, args):
        if "max_bytes" in client.schemas[tool]:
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
    elif mode == "fit_compact":
        args["fit_compact"] = True
    links = {}
    if budget == CAP:
        state[query["sample"], mode] = links
    if tool == "select":
        return select(call, args, client.schemas[tool], links)
    if tool == "handoff":
        predecessor = args["predecessor"]
        address = state.get((predecessor, "refs"), {}).get("pin") or state[predecessor, "default"]["pin"]
        observations = history(call, address)
        return dict(address=address, observations=list(observations.values()))
    if tool == "continuation":
        predecessor = args["predecessor"]
        continuation = state.get((predecessor, "refs"), {}).get("next") or state[predecessor, "default"].get("next")
        if not continuation:
            return dict(unsupported="no continuation")
        try:
            response = call(*continuation)
        except Rejected as exc:
            return dict(restart=str(exc))
        return dict(stale_page=response)
    if tool == "rule_trace":
        return trace(call, args)
    if tool in ("brief", "next_step"):
        return overview(call, tool, args)
    if query["family"] == "archive":
        return archived(call, args)
    return cards(call, tool, args, links)
