"""Проверки первичных записей без вызовов модели, продукта и перезапуска алгоритма выбора."""
from __future__ import annotations

from collections import defaultdict

from .dialog import ACK, DECIDE, START, _first, _second
from .graph import anchor, card, context, unpack, verify_fragment
from .wire import NATIVE, canonical, decode, digest, parse, size


def require(value, message):
    if not value:
        raise ValueError(message)


def restore(packet, codec):
    if codec != "compact":
        return decode(parse(canonical(packet)), codec)
    if packet["schema"] == NATIVE:
        return packet
    # Автономный пересчёт для проекции без вложенных evidence. Распаковку штатным
    # expand_context и точное сравнение с исходником делаем в момент передачи.
    require(packet["schema"] == "continuum.context-table/1", "Неизвестная схема")
    cards = []
    for item in packet["matches"]:
        body = item.copy()
        claims = body.pop("claims")
        require(not body.pop("checks") and not body.pop("evidence")["rows"], "Неожиданные свидетельства")
        restored = []
        for values in claims["rows"]:
            node = {k: v for k, v in zip(claims["columns"], values, strict=True) if v is not None}
            restored.append({**node, "evidence": []})
        cards.append({**body, "claims": restored})
    return {**packet, "schema": NATIVE, "matches": cards}


def check_cost(trace, unit, budget, *, live=False):
    first, second = trace["inputs"]
    ack = trace["ack"]
    require((live or ack == ACK) and trace["ack_bytes"] == len(ack.encode()), "Первое подтверждение")
    require(trace["ack_estimate"] > 0 or (live and ack == "" and trace["ack_estimate"] == 0),
            "Оценка подтверждения")
    for step in (first, second):
        require(step["text_bytes"] == len(step["text"].encode()) and step["estimated_text"] > 0, "Цена текста")
    require(first["input_bytes"] == first["text_bytes"] and first["estimated_input"] == first["estimated_text"],
            "Цена первой передачи")
    require(second["input_bytes"] == first["text_bytes"] + trace["ack_bytes"] + second["text_bytes"]
            and second["estimated_input"] == first["estimated_text"] + trace["ack_estimate"] + second["estimated_text"],
            "Неполная цена истории")
    require(trace["estimated_input"] == first["estimated_input"] + second["estimated_input"], "Сумма оценки")
    total = 0
    for frame in trace["frames"]:
        for direction in ("request", "response"):
            n = size(frame[direction])
            require(n == frame[f"{direction}_bytes"] and frame[f"{direction}_estimate"] > 0, "Цена обмена")
            total += n
        require(frame["processing_ms"] >= 0 and frame["exact"] is True, "Ошибка передачи")
    require(trace["wire_bytes"] == total and total > 0, "Цена обмена по частям")
    spent = total if unit == "bytes" else trace["estimated_input"]
    require(trace["overflow"] is (budget is not None and spent > budget), "Ошибка применения лимита")


def recover(batch, assignment, trace, *, live=False):
    budget = None if assignment["arm"] == "full" else assignment["budget"]
    check_cost(trace, assignment["unit"], budget, live=live)
    refs = {str(i): anchor(row["graph"]) for i, row in enumerate(batch, 1)}
    initial, rest = {}, defaultdict(list)
    require(len(trace["complete"]) == len(batch), "Отсутствуют статусы")
    for pos, part in enumerate(trace["frames"], 1):
        req, sent = part["request"], part["response"]
        require(req["part"] == pos, "Номер запроса")
        if pos > 1:
            require(req["refs"] == refs, "Смена снимка в запросе")
        elif assignment["scenario"] == "late":
            require("targets" not in req and all("target" not in item for item in sent.get("tasks", [])),
                    "Утечка цели в превью")
        restored = restore(sent["body"], sent["encoding"])
        require(part["decoded_bytes"] == size(restored), "Изменилась цена декодирования")
        verify_fragment({**sent, "body": restored}, pos, refs)
        nodes = unpack(restored["matches"])
        if pos == 1:
            initial = nodes
        else:
            for task, records in nodes.items():
                rest[task].extend(records)
    questions = [dict(task=i, target=r["target"]) for i, r in enumerate(batch, 1)]
    first, second = [m["text"] for m in trace["inputs"]]
    require(first.startswith(START) and second.startswith(DECIDE), "Подмена инструкции")
    require(first == _first(trace["frames"][0]["response"].get("tasks", []), initial)
            and second == _second(questions, rest, trace["state"]), "Данные читателя отличаются от пересылки")
    return [initial.get(i, []) + rest.get(i, []) for i in range(1, len(batch) + 1)]


def check_record(record, assignment):
    require(record["assignment"] == assignment, "Неожиданное назначение")
    require(record["digest"] == digest(record["trace"]), "Контрольная сумма")
    return record["trace"]


def codec_table(group, record):
    traces = check_record(record, dict(family=group[0]["family"], input_hash=digest(group)))
    expected = {(e, c) for e in ("full", "selected") for c in ("native", "compact", "161", "170", "170-rows")}
    for row in traces:
        pair = row["extent"], row["codec"]
        require(pair in expected, "Лишняя пара кодека")
        expected.remove(pair)
        full = row["extent"] == "full"
        original = context([card(i, r["graph"], r["graph"]["roots"] if full else [r["target"]], all_nodes=full)
                            for i, r in enumerate(group, 1)])
        restored = restore(row["packet"], row["codec"])
        require(row["input_hash"] == digest(original) and row["restored_hash"] == digest(restored),
                "Вход/выход кодека")
        require(row["exact"] is (canonical(original) == canonical(restored)), "Флаг обратимости")
        require(size(row["packet"]) == row["bytes"] and size(original) == row["native_bytes"], "Цена кодека")
        yield {k: v for k, v in row.items() if k != "packet"}
    require(not expected, "Пропущен кодек")
