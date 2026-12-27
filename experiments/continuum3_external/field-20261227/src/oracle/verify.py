"""Автономная проверка первичных записей эталона и полноты пересборки. Без вызова клиентов."""
from __future__ import annotations

import argparse
import json
from hashlib import sha256
from pathlib import Path

from .capture import identity, validate
from .journal import BASIS, decision, card_and_check, entries_and_files
from .snapshots import digest, wire, key_b, key_c, graph_c, values, clients


def same(left, right, reason):
    if wire(left) != wire(right):
        raise ValueError(reason)


def rows(folder, name):
    lines = (folder / (name + ".jsonl")).read_text("utf-8").splitlines()
    result = []
    for line in lines:
        row = json.loads(line)
        if wire(row) != line:
            raise ValueError("изменено каноническое представление или повтор поля")
        result.append(row)
    return result


def event(row):
    return row["family"], row["event"]


def index(records, key, expected):
    by_key = {key(r): r for r in records}
    if len(by_key) != len(records) or set(by_key) != set(expected):
        raise ValueError("пропуск, повтор или незапланированная строка")
    return by_key


def verify_a(record, observed, store, card_row, key, check):
    first, second = store
    for row in store:
        if row["duration_ns"] <= 0 or identity(row) != identity(record):
            raise ValueError("нет длительности или нарушена привязка замера Store")
    first = {k: v for k, v in first.items() if k not in {"repeat", "duration_ns"}}
    second = {k: v for k, v in second.items() if k not in {"repeat", "duration_ns"}}
    same(first, second, "расхождение повторов Store")
    reading = first["result"]
    spec, case = first["spec"], first["id"]
    old, new, public = [values(observed[k])[spec["slot"]] for k in ("before", "after", "public_probe")]
    entries, files, watched = entries_and_files(record, spec, old)
    same((reading["entries"], reading["files"], reading["watch"]), (entries, files, watched), "изменена опора")
    same((reading["initial"], reading["scope"], reading["version"]),
         (record["old_sha"], dict(version=record["new_sha"], strict=True, conditions="lab"), "2.7.4"),
         "изменена область Store")
    verdict = decision(reading["claim"], old, new)
    # Альтернативная проверка семантики именно пяти состояний этой узкой рамки.
    failure = None
    if spec["mode"] == "version":
        failure = "V"
    elif spec["affected"] == spec["source"]:
        failure = {"missing": "F", "withdraw": "W", "counter": "C"}[spec["mode"]]
    if (failure is None) != reading["included"] or reading["included"] != (verdict["store"] == "use"):
        raise ValueError("несогласованное действие Store")
    if failure and failure not in verdict["basis"]:
        raise ValueError("неверная причина отказа")
    meta = identity(record)
    if "square" in first:
        meta.update({k: first[k] for k in ("square", "condition", "factor")})
    card, probe = card_and_check(record, spec, old, public, reading, case, "square" in first)
    same(card_row["card"], card, "неверная карточка A или лишние подсказки")
    same(identity(card_row), identity(record), "неверная привязка карточки")
    same(key, dict(**meta, id=case, slot=spec["slot"], **verdict), "нарушена разметка A")
    if check is not None:
        same(check, dict(**meta, id=case, observation=probe), "изменена публичная проба")
    if set(verdict["basis"]) - BASIS.keys():
        raise ValueError("неизвестное основание")

def verify(root, split, records):
    validate(records, split)
    raw, corpus = root / "raw/oracle" / split, root / "corpus/oracle" / split
    all_events = set(map(event, records))
    a_cards = index(rows(corpus, "a_cards"), event, all_events)
    a_checks = index(rows(corpus, "a_checks"), event, all_events)
    a_key = index(rows(corpus, "a_key"), event, all_events)
    b_key = index(rows(corpus, "b_key"), event, all_events)
    c_graphs = index(rows(corpus, "c_graphs"), event, all_events)
    c_key = index(rows(corpus, "c_key"), event, all_events)
    cards = list(a_cards.values())
    if split == "dev":
        cards += rows(corpus, "a_contrast_cards")
    case_ids = [r["card"]["id"] for r in cards]
    if len(set(case_ids)) != len(case_ids):
        raise ValueError("повтор ID карточки")
    stores = index(rows(raw, "store"), lambda r: (r["id"], r["repeat"]),
                   {(case, i) for case in case_ids for i in (1, 2)})
    capture, = rows(raw, "capture")
    same(capture["events"], len(records), "неверный размер пакета")
    same(sha256((raw / "executions.jsonl").read_bytes()).hexdigest(), capture["log_sha256"], "изменён сырой лог")
    plan = [("primary", "before"), ("primary", "after"), ("replica", "after"),
            ("replica", "before"), ("public_probe", "after")]
    executions = index(rows(raw, "executions"), lambda r: (event(r), r["purpose"], r["side"]),
                       {(e, purpose, side) for e in all_events for purpose, side in plan})
    samples = {}
    for record in records:
        e, meta = event(record), identity(record)
        observed = {}
        for purpose, side in plan:
            row = executions[e, purpose, side]
            if (identity(row) != meta or row["record_sha256"] != digest(record)
                    or row["duration_ns"] <= 0 or row["status"] != "ok"
                    or row["sha256"] != digest(row["value"])):
                raise ValueError("невалидный первичный замер")
            value = row["value"]
            if purpose != "public_probe":
                same(row["clients"], clients(value), "изменён исход клиента")
            if purpose == "primary":
                observed[side] = value
            else:
                same(observed[side], value, "нестабильный внешний ответ")
            if purpose == "public_probe":
                observed[purpose] = value
        samples[e] = observed
        args = observed["before"], observed["after"]
        g = graph_c(record, *args)
        same(b_key[e], dict(**meta, **key_b(*args)), "ключ B не совпадает с полным повтором")
        same(c_graphs[e], dict(**meta, **g), "граф изменён после замера")
        same(c_key[e], dict(**meta, **key_c(**g)), "неверное замыкание C")
        case = a_cards[e]["card"]["id"]
        verify_a(record, observed, (stores[case, 1], stores[case, 2]), a_cards[e], a_key[e], a_checks[e])

    if split == "dev":
        donor_records = {event(r): r for r in records if r["role"] == "donor"}
        contrasts = rows(corpus, "a_contrast_cards")
        squares = {(m, c, f) for m in ("missing", "withdraw") for c in "xy" for f in "xy"}
        def cell(r):
            return r["square"], r["condition"], r["factor"]

        index(contrasts, cell, squares)
        verdicts = index(rows(corpus, "a_contrast_key"), cell, squares)
        for card in contrasts:
            e, case = event(card), card["card"]["id"]
            key = verdicts[cell(card)]
            verify_a(donor_records[e], samples[e], (stores[case, 1], stores[case, 2]), card, key, None)
            same(key["action"] == "use", card["condition"] != card["factor"], "нет разворота в квадрате")
    return len(records)


if __name__ == "__main__":
    from src.sources.provider import events
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=["dev", "heldout"])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    size = verify(args.root, args.split, events(args.split))
    print(f"{args.split}: {size} событий, A/B/C и повторы согласованы")
