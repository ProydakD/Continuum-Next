"""Фиксация снимков и отдельное повторное открытие без доступа к исходам."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from zipfile import ZipFile, ZIP_DEFLATED

from ..memory import Journal as Full
from ..sql import Journal as Sql
from .policy import plan
from .records import archive, digest, index, migrations, reader, require, seal

ENGINES = {"FULL": Full, "SQL": Sql}


def read_history(journal, events):
    event = events[0]
    request = dict(op="facts", cursor=len(events), scope=event["scope"],
                   version=event["version"], conditions=event["conditions"])
    packet = journal.query(request)
    expected = dict(rev=len(events), rows=[
        dict(event=row, rev=i, withdrawn=None) for i, row in enumerate(events, 1)])
    require(packet == expected, "пропуск или другая история")
    return [r["event"]["payload"] for r in packet["rows"]]


def histories(public):
    groups = {}
    for packet in public:
        visible = packet["visible"]
        require(digest(visible) == packet["view"], "подмена видимого входа")
        events = migrations(visible)
        item = groups.setdefault(digest(events), (events, []))
        item[1].append(packet)
    return groups


def measure(journal, started):
    elapsed = perf_counter_ns() - started
    return dict(elapsed_ns=elapsed, **({"store": journal.metrics()}
                if isinstance(journal, Full) else {}))


def prepare(out, scratch):
    """Фиксировать истину нельзя: только миграции из предъявляемого входа."""
    scratch.mkdir(parents=True, exist_ok=True)
    count = 0
    with (reader(out, "views") as (project_ids, public),
          archive(out, "prepared") as save,
          ZipFile(scratch / "snapshots.zip", "x", ZIP_DEFLATED, compresslevel=1) as snapshots,
          TemporaryDirectory(dir=scratch) as root):
        for project in sorted(project_ids):
            saved = []
            for key, (events, _) in histories(public(project)).items():
                record = {"history": key, "count": len(events)}
                for engine, journal_type in ENGINES.items():
                    started = perf_counter_ns()
                    with TemporaryDirectory(dir=root) as work:
                        db = Path(work) / "prefix.db"
                        with journal_type(db) as journal:
                            if engine == "FULL":
                                receipts = journal.apply_history(events)
                            else:
                                receipts = journal.apply_batch(events)
                            require(receipts == [dict(rev=i, repeated=False)
                                                 for i in range(1, len(events)+1)],
                                    "квитанции исходной истории")
                            initial = read_history(journal, events)
                        metrics = measure(journal, started)
                        wal = Path(str(db) + "-wal")
                        require(not wal.exists() or wal.stat().st_size == 0, "не закрыт WAL")
                        data = db.read_bytes()
                        snapshots.writestr(f"{project}/{key}/{engine}", data)
                        record[engine] = dict(sha256=sha256(data).hexdigest(),
                                              observed=digest(initial), **metrics)
                saved.append(record)
            save(project, saved)
            count += len(saved)
    return dict(histories=count, writes=count*2)


def choose(out, scratch):
    """Новый процесс. Только видимые поля и копии закрытых исходных префиксов."""
    count = 0
    with (reader(out, "views") as (project_ids, public),
          reader(out, "prepared") as (saved_ids, prepared),
          ZipFile(scratch / "snapshots.zip") as snapshots,
          archive(out, "reads") as reads, archive(out, "plans") as plans):
        require(project_ids == saved_ids, "не все истории")
        for project in sorted(project_ids):
            trace, choices = [], []
            expected = index(prepared(project), "history")
            groups = histories(public(project))
            require(groups.keys() == expected.keys(), "не все снимки")
            for key, (events, packets) in groups.items():
                record = dict(history=key, count=len(events), views=len(packets))
                recovered = {}
                for engine, journal_type in ENGINES.items():
                    started = perf_counter_ns()
                    data = snapshots.read(f"{project}/{key}/{engine}")
                    known = expected[key][engine]
                    require(sha256(data).hexdigest() == known["sha256"], "подмена снимка")
                    with TemporaryDirectory(dir=scratch) as work:
                        db = Path(work) / "restored.db"
                        db.write_bytes(data)
                        with journal_type(db) as journal:
                            recovered[engine] = read_history(journal, events)
                        record[engine] = measure(journal, started)
                    require(digest(recovered[engine]) == known["observed"], "ошибка восстановления")
                    record[engine]["observed"] = known["observed"]
                require(recovered["SQL"] == recovered["FULL"], "SQL расходится с FULL")
                trace.append(record)
                for packet in packets:
                    decisions = plan(packet["visible"], recovered["FULL"], recovered["SQL"])
                    choices.append(dict(view=packet["view"], history=key, decisions=decisions))
            reads(project, trace)
            plans(project, choices)
            count += len(choices)
    seal(out, "choices", ("views", "prepared", "reads", "plans"))
    return dict(fixed_views=count)
