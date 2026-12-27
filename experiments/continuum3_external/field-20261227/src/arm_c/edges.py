"""Искусственные пробы отдельно от семей и пар внешнего пилота."""
from __future__ import annotations

from copy import deepcopy

from . import ACK, exchange, score, start
from .checks import require
from .graph import anchor, card, context, verify_fragment
from .mini import mini
from .plan import write
from .wire import canonical, roundtrip, size


def fixtures():
    seed = mini(1)[0]["graph"]
    one = card(1, seed, ["r1"])
    yield "empty", context([])
    yield "one", context([one])
    cards = []
    for i in range(9):
        item = deepcopy(one)
        item["task_id"] = str(i + 1)
        item["claims"][-1]["action"] = "use" if i == 7 else "recheck"
        cards.append(item)
    yield "rare_action", context(cards)
    mixed = deepcopy(cards)
    for i, item in enumerate(mixed):
        item["claims"] = item["claims"][:1 + i % 3]
        item["claims"][0]["text"] = ("雪" * i) if i % 2 else ("область" * i)
        item["claims"][0]["requires"] = list(map(str, range(i)))
    yield "different_lengths", context(mixed)
    yield "reordered", context(list(reversed(mixed)))
    packed = deepcopy(one)
    packed["claims"] = [{"id": f"k{i}", "requires": [], "evidence": [], "state": "present",
                          "observation_value": i, "scope": "field", "text": "row",
                          **({} if i == 1 else {"optional": (None, None, False, 0)[i % 4]})}
                         for i in range(12)]
    yield "explicit_null", context([packed])


def codec_checks():
    for name, obj in fixtures():
        for codec in ("native", "compact", "161", "170", "170-rows"):
            packet, restored, exact = roundtrip(obj, codec)
            projection = name == "explicit_null" and codec == "compact"
            require(exact != projection, f"{name}/{codec}: нарушен тест точного JSON")
            yield dict(case=name, codec=codec, original=obj, packet=packet, restored=restored,
                       before=size(obj), after=size(packet), exact=exact,
                       status="outside_stock_projection" if projection else "exact")


def disruptions():
    for change in ("snapshot", "scope", "silent_revision"):
        rows = mini(1)
        after = deepcopy(rows)
        updated = after[0]["graph"]
        if change == "silent_revision":
            updated["nodes"][0]["revoked"] = True
        else:
            updated[change] = "changed"
            for node in updated["nodes"]:
                node["version" if change == "snapshot" else "scope"] = "changed"
        first = start(rows, "combined")
        first.finish(["r1"], ACK, current=[updated])
        fresh = exchange(after, "combined")
        require(first.state == "restart" and first.complete == [False] and fresh.complete == [True],
                "Не удалось безопасно начать заново")
        failed, retry = first.trace(), fresh.trace()
        yield dict(case=change, delivered=False, correct_refusal=True, cancelled=failed, retry=retry,
                   total_wire_bytes=failed["wire_bytes"] + retry["wire_bytes"],
                   estimated_input_new_session=failed["estimated_input"] + retry["estimated_input"],
                   total_calls=len(failed["frames"]) + len(retry["frames"]))


def fragmented():
    graph = mini(1)[0]["graph"]
    refs = {"1": anchor(graph)}
    parts = [dict(part=i, refs=refs, body=context([card(1, graph, [root])])) for i, root in enumerate(graph["roots"], 1)]
    for name, seq in (("ordered", [0, 1]), ("skip", [1]), ("tail", [0]),
                      ("duplicate", [0, 0, 1]), ("reorder", [1, 0])):
        try:
            for i, pos in enumerate(seq, 1):
                verify_fragment(parts[pos], i, refs)
            require(len(seq) == len(parts), "restart: неполный набор")
            rejected = False
        except ValueError:
            rejected = True
        require(rejected == (name != "ordered"), "Не замечено нарушение порядка")
        yield dict(case=name, indices=seq, parts=parts, rejected=rejected)


def repeated():
    # Каждый вопрос независим. Одно и то же основание повторно оплачивается при следующем вопросе.
    rows = mini(1)
    traces = []
    for i in range(12):
        rows[0]["target"] = "r1" if i % 2 == 0 else "r2"
        result = exchange(rows, "combined")
        ids = [node["id"] for node in result.last_nodes[1]]
        require(result.complete == [True] and ids.count("p") == ids.count("m") == 1, "Повтор предка")
        traces.append(result.trace())
    return dict(case="shared", requests=len(traces), traces=traces, total_wire_bytes=sum(t["wire_bytes"] for t in traces),
                estimated_input=sum(t["estimated_input"] for t in traces))


def revoke():
    rows = mini(2)
    row = rows[1]
    row["graph"]["nodes"][0]["revoked"] = True
    key = [dict(family=r["family"], event=r["event"], target=r["target"], action="recheck",
                closure=[r["target"], "m", "p"], basis=["m", "p"]) for r in rows]
    response = canonical(dict(answers=[dict(task=i, action=a, basis=["p", "m"])
                                       for i, a in enumerate(("recheck", "use"), 1)]))
    scored = score(rows, key, "combined", ACK, response)
    require(scored[0]["metrics"]["success"] == 1 and "false_use" in scored[1]["metrics"]["incidents"],
            "Ложное разрешение при отзыве")
    return dict(case="revocation", rows=rows, synthetic_key=key, injected_response=response, scored=scored)


def edges(out):
    write(out / "codec_edges.jsonl", list(codec_checks()))
    write(out / "restart.jsonl", list(disruptions()))
    write(out / "fragments.jsonl", list(fragmented()))
    write(out / "repeated.json", repeated())
    write(out / "revocation.json", revoke())
