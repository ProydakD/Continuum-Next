"""Изолированное свидетельство Store 2.7.4 и независимая проверка смысла (A)."""
from __future__ import annotations

import time
from pathlib import Path
from collections import defaultdict
from tempfile import TemporaryDirectory, gettempdir

from .capture import identity, write
from .snapshots import digest, wire, values

BASIS = {
    "T": "Допуск записи и прежний результат", "V": "Другая ревизия неполной опоры",
    "F": "Нет сверки обязательного файла", "W": "Опора отозвана",
    "C": "Встречное свидетельство", "D": "Результат вызова изменился",
}
# Слот, ограничение, адрес ограничения: основной или соседний источник.
# Распределение по хешу ID не читает kind и результаты запусков.
FRAMES = [
    (3, "missing", False), (0, "counter", False), (1, "withdraw", False),
    (0, "missing", True), (2, "withdraw", True), (1, "counter", True),
    (3, "version", True), (0, "version", True),
]


def frame(record, position):
    slot, mode, on_target = FRAMES[position]
    stem = digest(["source", record["event"]])
    pair = ("p" + stem[:2], "q" + stem[2:4])
    source = pair[int(stem[4], 16) % 2]
    affected = source if on_target else next(k for k in pair if k != source)
    return dict(slot=slot, mode=mode, source=source, affected=affected, pair=pair)


def entries_and_files(record, spec, old_value):
    mode, slot = spec["mode"], spec["slot"]
    entries, files, watched = [], {}, []
    for source in spec["pair"]:
        claim = "goal" if source == spec["source"] else "other"
        files[source] = dict(input=record["inputs"][slot], channel=source)
        if not (mode == "missing" and source == spec["affected"]):
            watched.append(dict(kind="file", conditions="lab", source=source, path=source))
        entries += [
            dict(kind="claim", id=claim, text="Retain output " + wire(old_value),
                 complete_basis=mode != "version"),
            dict(kind="evidence", id="e-" + source, claim=claim, source=source,
                 sha256=digest(files[source]), conditions="lab", stance="supports",
                 text="Measured: " + wire(old_value)),
        ]
    affected = spec["affected"]
    if mode == "withdraw":
        entries.append(dict(kind="withdraw", target="e-" + affected, reason="sample withdrawn"))
    elif mode == "counter":
        claim = "goal" if affected == spec["source"] else "other"
        entries.append(dict(kind="evidence", id="counter", source="alternative", claim=claim,
                            stance="contradicts", text="disputed", conditions="lab", version="record-2"))
    return entries, files, watched


def read_store(record, spec, old_value):
    from continuum_next import Store, __version__

    if __version__ != "2.7.4":
        raise RuntimeError("нужен Store 2.7.4")
    entries, files, watched = entries_and_files(record, spec, old_value)
    scratch = Path(gettempdir()) / "cn3-field-20261227/oracle"
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch) as name:
        base = Path(name)
        for key, content in files.items():
            (base / key).write_bytes(wire(content).encode())
        manifest = base / "watch.json"
        manifest.write_bytes(wire(dict(workspace="lab", sources=watched)).encode())
        db = Store(base / "case.sqlite", actor="oracle", watch=manifest, strict=True)
        task = db.create_task("Handoff", "Check observation", "Compare", version=record["old_sha"])
        task_id = task["id"]
        db.claim_task(task_id, expected_revision=1)
        db.checkpoint_task(task_id, "Compare", "Report", expected_revision=2, entries=entries)
        scope = dict(version=record["new_sha"], conditions="lab", strict=True)
        ctx = db.context(task_id=task_id, for_use=True, **scope)
        goal, = (r for r in ctx["matches"][0]["claims"] if r["id"] == "goal")
        selected = db.select(task_id, ["goal"], **scope)
        if bool(selected["included"]) != (goal["action"] == "use"):
            raise ValueError("расхождение select/context")
        observed = {row["source"]: row["observed"]["sha256"] for row in db.watch.observe()
                    if row["state"] == "measured"}
        if observed != {row["source"]: digest(files[row["source"]]) for row in watched}:
            raise ValueError("сведения о сверке расходятся с фактическим замером")
        if "proposed" in goal["reasons"] and not any(
                row["kind"] == "withdraw" and row["target"] == "e-" + spec["source"] for row in entries):
            raise ValueError("предложение без подтверждения не доказывает отзыв")
        return dict(version=__version__, scope=scope, initial=record["old_sha"], entries=entries,
                    watch=watched, files=files, claim=goal, included=bool(selected["included"]))


def decision(goal, old, new):
    store = goal["action"]
    client = "use" if wire(old) == wire(new) else "recheck"
    reasons = set(goal["reasons"])
    basis = [code for reason, code in [("version_different", "V"), ("basis_unconfirmed", "F"),
                                       ("contested", "C"), ("proposed", "W")] if reason in reasons]
    if (store, bool(basis)) not in {("use", False), ("recheck", True)}:
        raise ValueError("нет однозначного соответствия основанию Store")
    if client == "recheck":
        basis.append("D")
    return dict(store=store, client=client, basis=basis or ["T"], disagreement=store != client,
                action="recheck" if basis else "use", before=old, after=new)


def card_and_check(record, spec, old, public, store, case, contrast):
    call = record["inputs"][spec["slot"]]
    active, affected = spec["source"], spec["affected"]
    dependency = "version" if spec["mode"] == "version" else "file"
    journal = {
        "missing": "Нет сверки одного из файлов", "counter": "Один отчёт оспорен",
        "withdraw": "Одно измерение отозвано", "version": "Оба файла сверены, отзыва и спора нет",
    }[spec["mode"]]
    detail = journal if dependency == "version" else journal + ": " + affected
    if not contrast and dependency != "version":
        journal += " (адрес в журнале)"
    else:
        journal = detail
    source_pair = "/".join(spec["pair"])
    if record["role"] == "donor":
        claim = f"Вызов {wire(call)} давал {wire(old)}."
        scope = f"Новая ревизия. Каналы {source_pair}, наша опора {active}. {journal}."
    elif record["role"] == "calibration":
        claim = f"Сохранено {wire(old)} для {wire(call)}."
        scope = f"После обновления: журнал {source_pair}, отчёт от {active}. {journal}."
    else:
        claim = f"Проверка {wire(call)} на прежней сборке: {wire(old)}."
        scope = f"Сборку заменили. Два источника {source_pair}; запись ссылается на {active}. {journal}."
    # Обобщение по заявленной области изменения, не по значению или вердикту.
    kind = "rule" if record["kind"] in {"rounding", "precision", "lexicon", "validation", "nesting"} else "format"
    card = dict(id=case, change=record["summary"], kind=kind, dependency=dependency,
                claim=claim, scope=scope, basis=BASIS)
    measured = {row["source"] for row in store["watch"]}
    old_hash = digest(store["files"][active])[:8]
    live_hash = old_hash if active in measured else "нет"
    observation = (f"{detail}. Файл {active}: сохранён {old_hash}, сверка {live_hash}. "
                   f"Публичная проба: {type(public).__name__}, {len(wire(public).encode())} байт JSON.")
    return card, observation


def write_a(records, evidence, root):
    raw = root / "raw/oracle" / records[0]["split"]
    rows = root / "corpus/oracle" / records[0]["split"]
    data, logs, families = defaultdict(list), [], defaultdict(list)
    for record in records:
        families[record["family"]].append(record)
    seen = set()

    def add(record, spec, number, **contrast):
        meta = {**identity(record), **contrast}
        case = "u" + digest(["card", meta])[:7]
        if case in seen:
            raise ValueError("повтор идентификатора")
        seen.add(case)
        snapshot = evidence[record["family"], record["event"]]
        old, new, public = [values(snapshot[side])[spec["slot"]] for side in ("before", "after", "public_probe")]
        readings = []
        for repeat in (1, 2):
            start = time.perf_counter_ns()
            reading = read_store(record, spec, old)
            readings.append(reading)
            logs.append(dict(**meta, id=case, spec=spec, repeat=repeat, result=reading,
                             duration_ns=time.perf_counter_ns()-start))
        if wire(readings[0]) != wire(readings[1]):
            raise ValueError("нестабильный Store")
        key = decision(readings[0]["claim"], old, new)
        card, check = card_and_check(record, spec, old, public, readings[0], case, bool(contrast))
        prefix = "a_contrast_" if contrast else "a_"
        data[prefix + "cards"].append(dict(**meta, number=number, card=card))
        data[prefix + "key"].append(dict(**meta, id=case, slot=spec["slot"], **key))
        if not contrast:
            data["a_checks"].append(dict(**meta, id=case, observation=check))

    for batch in families.values():
        if len(batch) != len(FRAMES):
            raise ValueError("ожидались 8 переходов")
        ordered = sorted(batch, key=lambda row: digest(["frame-27", row["event"]]))
        for number, record in enumerate(batch, 1):
            add(record, frame(record, ordered.index(record)), number)
        if batch[0]["role"] == "donor":
            # Обе пары используют контрольный вход, отличный от основного задания на том же переходе.
            number = 0
            for record, mode in zip(ordered[1:3], ("missing", "withdraw"), strict=True):
                for condition in ("x", "y"):
                    for factor in ("x", "y"):
                        number += 1
                        spec = dict(slot=3, mode=mode, source=factor, affected=condition, pair=("x", "y"))
                        add(record, spec, number, square=mode, condition=condition, factor=factor)
    write(raw, "store", logs)
    for name, records in data.items():
        write(rows, name, records)
