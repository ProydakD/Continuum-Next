"""Проверить результаты разработки и передать их в новый журнал. Без сети и ключей."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_next import Store
from continuum_next.watch import Watch
from experiments import comparison
from tools import benchmark_suggestions

ROOT = Path(__file__).resolve().parents[1]
WATCH = ROOT / "continuum.pilot-exit-code.watch.json"
WS = "continuum-next"


def _measurements() -> dict:
    rows = Watch(WATCH).observe()
    if not all(row["state"] == "measured" for row in rows):
        raise ValueError(f"источники пилота недоступны; проверьте {WATCH.name}")
    return {row["source"]: row["observed"]["sha256"] for row in rows}


def _scores(panel: str) -> str:
    folder = ROOT / "artifacts" / ("comparison-" + panel)
    result = comparison.evaluate(folder)
    if (result != json.loads((folder / "summary.json").read_bytes()) or result["status"] != "complete"
            or result["mode"] != "live" or result["switch_gate_passed"]):
        raise ValueError("изменилось основание решения о переходе; пересмотрите пилот")
    holdout = result["holdout"]
    scores = ", ".join(f"{key}: {row['exact']}/{row['cases']}" for key, row in holdout.items())
    return f"Панель {panel}: {scores}."


def _verify() -> tuple[str, str, str]:
    transfer = f"{_scores('01')} {_scores('02')} Условия отключения MemPalace не выполнены."
    reuse = comparison.check_use(ROOT / "artifacts/comparison-02")
    if (reuse != json.loads((ROOT / "artifacts/reuse-01/summary.json").read_bytes())
            or reuse["status"] != "complete"):
        raise ValueError("изменились действия или состав выдачи для применения")
    actions = (f"Срез --for-use: {reuse['correct']}/{reuse['cases']} решений по API. "
               "Старые ответы скрыты, соседние правки не заблокированы. Это проверка кода, не ответов модели.")
    observed = benchmark_suggestions.run()
    original = json.loads((ROOT / "artifacts/suggestions-05/summary.json").read_bytes())
    previous = json.loads((ROOT / "artifacts/suggestions-23/summary.json").read_bytes())
    with_warnings = json.loads((ROOT / "artifacts/suggestions-24/summary.json").read_bytes())
    archived = (ROOT / "artifacts/suggestions-25/summary.json").read_bytes()
    before_bindings = json.loads(archived)
    bindings = (ROOT / "artifacts/suggestions-bindings/summary.json").read_bytes()
    before_exit_codes = json.loads(bindings)
    current = json.loads((ROOT / "artifacts/suggestions-exit-code/summary.json").read_bytes())
    for field in ("suggestions_sha256", "receipts_sha256", "node_junit_sha256"):
        if observed[field] != current[field]:
            raise ValueError(f"изменился код пилота: {field}")
    # Единственное изменение разметки: четыре явные подсказки для ручного контроля порога.
    warning = "У вывода нет точного машинного критерия. Вручную сверьте порог и смысл замера."
    added = {1: [0, 2, 3], 4: [1]}
    for reference in (original, previous, with_warnings, before_bindings, before_exit_codes, current):
        for field in ("schema", "fixture_sha256", "cases", "signals", "manual", "proposed", "published", "exact", "errors"):
            if observed[field] != reference[field]:
                raise ValueError(f"разошлись результаты подбора оснований: {field}")
        pairs = zip(observed["trials"], reference["trials"], strict=True)
        for i, (actual, expected) in enumerate(pairs):
            warnings = expected["warnings"]
            if reference is original or reference is previous:
                warnings = warnings + [[index, warning] for index in added.get(i, [])]
            if (actual["warnings"] != warnings
                    or any(actual[field] != expected[field] for field in ("topic", "labels", "errors"))):
                raise ValueError("изменились привязки или предупреждения в отдельной передаче")
    # После смены suggestions.py сверяем прежний отпечаток вместе с остальными байтами архива.
    if sha256(archived).hexdigest() != "e48048671e9c9f45976bb22470811c7af2e36089c2c7e5e2c3ccdfa3feaa347a":
        raise ValueError("изменён архив пилота 2.5 до добавления карты владельца")
    if sha256(bindings).hexdigest() != "720cd0beb200fdb27fc382b6da91f6fd84eb220f62aab556ae22cf2c72815908":
        raise ValueError("изменён архив пилота до учёта кода завершения процесса")
    links = (f"Без карты владельца: точных передач {observed['exact']}/{observed['cases']}, "
             f"ложных связей {observed['errors']['false_links']}. Нужна проверка при смене имени теста.")
    return transfer, links, actions


def _record(store: Store, digests: dict, key: str, title: str, result: str, inputs: dict) -> str:
    task = store.create_task(title, "Проверить воспроизводимость основания", "Сверить замеры", WS,
                             request_key=f"{key}-01")["id"]
    store.claim_task(task, WS, expected_revision=1)
    entries = []
    for label, description in inputs.items():
        source = label if ":" in label else f"{key}:{label}"
        name = source.split(":", 1)[1]
        entries.extend([dict(kind="claim", id=name, text=description),
                        dict(kind="evidence", id="file." + name, text="Проверено в локальном прогоне",
                             source=source, conditions="local", sha256=digests[source],
                             stance="supports", claim=name)])
    report = f"{key}:summary"
    entries.extend([dict(kind="claim", id="result", text=result,
                         requires=[row["id"] for row in entries if row["kind"] == "claim"]),
                    dict(kind="evidence", id="report", text=result, source=report, conditions="local",
                         sha256=digests[report], stance="supports", claim="result")])
    store.finish_task(task, result, WS, expected_revision=2, entries=entries, conclusions=["result"])
    return task


def start(destination: Path | None = None) -> dict:
    if destination and (destination.is_symlink() or destination.exists()):
        raise FileExistsError("укажите новый файл; для продолжения откройте существующий журнал через --db")
    digests = _measurements()
    transfer, links, actions = _verify()
    with tempfile.TemporaryDirectory() as work:
        db = Path(work) / "pilot.sqlite3"
        store = Store(db, actor="pilot-audit", watch=WATCH)
        study = _record(store, digests, "comparison", "Сравнение MemPalace и Continuum", transfer, {
            "plan": "Задачи, бюджеты и условия перехода совпали с протоколом.",
            "retrieval": "Результаты поиска относятся к исходному набору.",
            "trials": "Сопоставлены ответы и отпечатки запросов трёх вариантов.",
            "natural-plan": "Вторая панель: вопросы без названий целевых задач.",
            "natural-retrieval": "Выдачи сопоставлены с новыми вопросами.",
            "natural-trials": "Проверены ответы на второй панели, включая ошибки читателя.",
            "natural-summary": "Сводка второй панели совпала с пересчётом.",
            "engine": "Применена одна процедура пересчёта для обоих архивов."})
        rule = store.publish_rule("migration.evidence", "Не отключать MemPalace без проверки качества и переноса.", WS,
                                  kind="constraint", scope="Пилот перехода", reason=transfer,
                                  source="comparison:summary", sha256=digests["comparison:summary"],
                                  conditions="local", expected_revision=0, origin_task=study, origin_evidence="report")
        benchmark = _record(store, digests, "suggestions", "Точность связей между проверками", links, {
            "cases": "Разметка совпала с исходным набором передач.",
            "parser": "Проверена версия разбора результатов тестов.",
            "engine": "Отбор выполнен заново, без публикации.",
            "node": "Сверен отпечаток разбора Node JUnit.",
            "bindings": "Метки и предупреждения совпали с результатом до учёта кода завершения.",
            "unassisted": "Сохранены связи и предупреждения 2.5 без карты владельца.",
            "warnings": "Привязки и предупреждения сопоставлены со снимком 2.4.",
            "previous": "Отдельно проверена разница четырёх предупреждений с серией 2.3.",
            "baseline": "Проверены исторические привязки, ошибки и предупреждения."})
        guarded = _record(store, digests, "reuse", "Применение решений после изменения API", actions, {
            "comparison:natural-plan": "Проверены целевые решения по API на второй панели.",
            "comparison:engine": "Контрольные и изменённые контракты проверены по исходной разметке.",
            "code:store": "Записи повторно созданы во временном журнале.",
            "code:impact": "Повторно зарегистрированы изменения источников.",
            "code:index": "Индекс и полное воспроизведение дали одинаковые ответы.",
            "code:context": "У неприменимых выводов не показаны старые ответы."})
        next_tasks = [
            store.create_task("Проверить перенос на одном проекте", "Сравнить число заметок и происхождение",
                              "Согласовать обезличенную копию одного wing. Начать с отчёта без записи.",
                              WS, request_key="pilot-transfer", related=[study, rule["id"]]),
            store.create_task("Проверить переименования тестов", "Измерить ошибки связей после смены имён",
                              "Разметить новые передачи до подсказок агента. Не включать общую автозапись.",
                              WS, request_key="pilot-renames", related=[benchmark]),
            store.create_task("Проверить применение решений на новых вопросах", "Отделить ошибку поиска от ошибки ответа",
                              "Зафиксировать новые истории до поиска. Сравнить обычный context и --for-use.",
                              WS, request_key="pilot-reuse", related=[study, guarded]),
        ]
        reader = Store(db, actor="next-session", scope=WS, watch=WATCH)
        if (_measurements() != digests or reader.scan(WS)["watch"]["pending"]
                or not reader.project_rules(WS, key=rule["key"])["rules"][0]["current"]):
            raise ValueError("источники изменились во время проверки")
        for task in next_tasks:
            packet = reader.context(workspace=WS, task_id=task["id"])
            if not set(task["related"]) <= {item["task_id"] for item in packet["matches"]}:
                raise ValueError("при передаче потеряно основание")
        report = {"workspace": WS, "results": [transfer, links, actions], "rule": rule["key"], "audit": reader.audit(WS),
                  "open": {task["title"]: task["id"] for task in next_tasks}, "saved": None}
        if destination:
            destination.parent.mkdir(exist_ok=True, parents=True)
            report["saved"] = str(store.backup(destination))
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save-as", type=Path, help="новый журнал, иначе временная проверка без сохранения")
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(start(parser.parse_args().save_as), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")
