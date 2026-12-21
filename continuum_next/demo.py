"""Безопасная демонстрация на отдельной базе, без моделей и API."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from .store import ConflictError, Store


def scenario(path: Path) -> dict:
    alice = Store(path, actor="Alice")
    task = alice.create_task("Контроль замеров", "Проверить порог задержки 150 мс", "Сверить часы")
    key = task["id"]
    alice.claim_task(key, expected_revision=1)
    alice.checkpoint_task(key, "Повторить сверку", "В серии максимум 139 мс", expected_revision=2, entries=[
        {"kind": "claim", "id": "clock", "text": "Часы синхронизированы",
         "scope": "Стенд S1", "test": "Сравнить с независимым таймером"},
        {"kind": "evidence", "id": "ping", "claim": "clock", "stance": "supports",
         "source": "bench:first", "text": "Начальное расхождение 2 мс"},
        {"kind": "claim", "id": "sla", "text": "Задержка укладывается в 150 мс", "requires": ["clock"]},
        {"kind": "evidence", "id": "sample", "claim": "sla", "stance": "supports",
         "source": "bench:latency", "text": "40 измерений, максимум 139 мс"},
    ])
    bob = Store(path, actor="Bob")
    bob.claim_task(key, expected_revision=3)
    bob.checkpoint_task(key, "Измерить заново с монотонным таймером",
                        "Обнаружен дрейф. Прежнего замера недостаточно.", expected_revision=4, entries=[
                            {"kind": "evidence", "id": "drift", "claim": "clock", "stance": "contradicts",
                             "source": "bench:reference", "text": "Конечное расхождение 32 мс"}])
    carol = Store(path, actor="Carol")
    packet = carol.handoff(key)
    packet["before"] = {c["id"]: c["state"] for c in carol.handoff(key, revision=3)["claims"]}
    packet["audit"] = carol.audit()
    return packet


def export_scenario(path: Path) -> dict:
    """Два открытия отдельного экспорта; ничего не читаем из записанной метки источника."""
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        export = Path(scratch) / "export.csv"
        export.write_bytes(b"items\n16\n")
        author = Store(path, actor="Alice")
        task = author.create_task("Сверка экспорта", "Подтвердить 16 позиций", "Сравнить с реестром",
                                  version="v1")["id"]
        author.claim_task(task, expected_revision=1)
        author.checkpoint_task(task, "Сверить перед сдачей", "16 строк совпали", expected_revision=2, entries=[
            {"kind": "claim", "id": "count", "text": "В экспорте 16 позиций", "test": "Пересчитать строки"},
            {"kind": "evidence", "id": "sample", "claim": "count", "source": "export.csv",
             "text": "Зафиксировано 16 позиций", "stance": "supports", "conditions": "local",
             "sha256": sha256(export.read_bytes()).hexdigest()},
            {"kind": "claim", "id": "match", "text": "Можно принять сверку", "requires": ["count"]},
            {"kind": "evidence", "id": "register", "claim": "match", "source": "register",
             "text": "Реестр содержит 16 позиций", "stance": "supports", "conditions": "local"},
            {"kind": "claim", "id": "format", "text": "Проверка формата реестра пройдена"},
            {"kind": "evidence", "id": "schema", "claim": "format", "source": "register",
             "text": "Имена столбцов соответствуют схеме", "stance": "supports", "conditions": "local"},
        ])
        auditor = Store(path, actor="Bob")
        auditor.claim_task(task, expected_revision=3)
        for revision, count in ((4, 16), (5, 15)):
            if count == 15:
                export.write_bytes(b"items\n15\n")
            auditor.verify_source(task, "sample", expected_revision=revision, conditions="local",
                                  sha256=sha256(export.read_bytes()).hexdigest(), reason=f"В файле: {count}")
        try:
            auditor.finish_task(task, "Совпадает", expected_revision=6, conclusions=["match"])
        except ConflictError:
            auditor.checkpoint_task(task, "Пересчитать экспорт и опубликовать свежий замер",
                                    "16 → 15. Прежняя сверка заблокирована.", expected_revision=6)
        else:
            raise RuntimeError("stale conclusion accepted")
        reader = Store(path, actor="Carol")
        packet = reader.handoff(task)
        packet["before"] = {c["id"]: c["state"] for c in reader.handoff(task, revision=5)["claims"]}
        packet["audit"] = reader.audit()
        return packet


def impact_scenario(path: Path) -> dict:
    """Десять клиентов одного контракта, контрольная задача и независимая читающая сессия."""
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        source = Path(work) / "orders.json"
        source.write_bytes(b'{"quantity":"integer"}\n')
        digest = sha256(source.read_bytes()).hexdigest()
        manifest = Path(work) / "watch.json"
        manifest.write_text(json.dumps({"workspace": "lab", "sources": [
            {"kind": "file", "source": "api:orders", "conditions": "local", "path": source.name}
        ]}), encoding="utf-8")
        author = Store(path, actor="author")
        ids = []
        for i in range(11):
            name = "api:orders" if i < 10 else "api:users"
            key = author.create_task(f"Клиент {i + 1}", "Проверить контракт", "Сверить", related=ids[:1])["id"]
            ids.append(key)
            author.claim_task(key, expected_revision=1)
            author.finish_task(key, "Клиент совместим", expected_revision=2, conclusions=["client"], entries=[
                dict(kind="claim", id="schema", text="Поле имеет тип integer"),
                dict(kind="evidence", id="spec", claim="schema", stance="supports", text="Прочитан контракт",
                     source=name, conditions="local", sha256=digest),
                dict(kind="claim", id="client", text="Клиент совместим", requires=["schema"]),
                dict(kind="evidence", id="check", claim="client", stance="supports",
                     text="Пройден тест клиента", source=f"test:{i}", conditions="local"),
            ])
        source.write_bytes(b'{"quantity":"string"}\n')
        reader = Store(path, actor="reviewer", watch=manifest)
        preview = reader.scan()
        applied = reader.scan(confirm=preview["digest"])
        repeated = reader.scan(confirm=preview["digest"])
        fresh = Store(path)
        now = [fresh.handoff(key)["claims"][-1]["state"] for key in ids]
        history = sum(fresh.handoff(key, revision=3)["claims"][-1]["state"] == "supported" for key in ids)
        if (now != ["needs_revalidation"] * 10 + ["supported"] or history != 11
                or applied["affected_tasks"] != 10 or repeated["status"] != "repeated"):
            raise RuntimeError("unexpected impact result")
        return {"schema": "continuum.demo-impact/1", "affected_tasks": applied["affected_tasks"],
                "example_path": preview["tasks"][0]["claims"][-1]["path"], "control": now[-1],
                "previous_supported": history, "repeat": repeated["status"], "audit": fresh.audit(),
                "task_id": ids[0], "control_id": ids[-1]}


def demo(destination: Path | None, *, export: bool = False, impact: bool = False) -> dict:
    create = impact_scenario if impact else export_scenario if export else scenario
    if destination:
        with destination.open("xb"):
            pass
        return {**create(destination), "demo_db": str(destination.resolve())}
    with tempfile.TemporaryDirectory(dir=".") as scratch:
        return create(Path(scratch) / "demo.sqlite3")
