"""Локальная консоль. Семантика операций одинакова с MCP."""
from __future__ import annotations

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import sqlite3
import sys

from . import __version__, mempalace_import, project_cli, receipts, suggest_cli
from .compact import compact_context
from .demo import demo
from .ledger import unique_fields
from .memory import ProjectStore
from .projects import bind_archive, resolve_project
from .retrieval import MODES as RETRIEVAL_MODES
from .store import DEFAULT_DB, ConflictError, IntegrityError, Store, storage_busy


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="continuum-next", description="Continuum Next · журнал задач и свидетельств")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--auto", action="store_true", help="память текущего проекта в личном профиле")
    p.add_argument("--home", type=Path, help="абсолютный каталог личного профиля для --auto")
    p.add_argument("--db", type=Path,
                   help="файл SQLite (по умолчанию .continuum-next/state.sqlite3)")
    p.add_argument("--workspace", help="пространство внутри базы (по умолчанию lab)")
    p.add_argument("--review-scope", help="checkout (Git --auto), branch:NAME, project или release:ID:SHA256")
    p.add_argument("--strict", action="store_true", help="требовать совместимые условия и версию оснований")
    p.add_argument("--actor", help="имя участника, обязательно для аренды и записи результата")
    p.add_argument("--json", action="store_true", help="машинный формат")
    p.add_argument("--watch", type=Path, help="доверенный JSON-манифест локальных сверок")
    p.add_argument("--encoder-dir", type=Path, help="каталог локальной ONNX-модели для reindex, upgrade и context --semantic")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="команда")
    sub.add_parser("project", help="проверить привязку --auto без создания БД")
    bind = sub.add_parser("bind-archive", help="предпросмотр привязки точного раздела архива к проекту (--auto)")
    bind.add_argument("wing")
    bind.add_argument("--confirm", metavar="DIGEST", help="подтвердить просмотренную привязку")
    recall = sub.add_parser("recall", help="актуальные выводы и отдельно архивные подсказки (--auto)",
                            epilog="Для superseded_by проверьте context --task ID --for-use. "
                                   "Архив возвращается на первой странице.")
    recall.add_argument("query")
    recall.add_argument("--limit", type=int, default=5)
    recall.add_argument("--conditions")
    recall.add_argument("--version")
    recall.add_argument("--no-archive", action="store_true")
    recall.add_argument("--page", help="first для первой страницы задач, далее current.next_page при тех же условиях")
    quote_help = ("Для команды «Цитаты» повторите перед show те же глобальные параметры "
                  "(--db, --watch, --strict, --workspace, --review-scope или --auto с --home). "
                  "Вместо … укажите ID доступных свидетельств. Сохраните порядок исходных --claim-ids.")
    retrieve = sub.add_parser("retrieve", help="выбрать способ чтения или указать его вручную",
                              description="Строгое чтение в текущем пространстве. Для применения укажите "
                                          "--version и --conditions. При конфликте с меткой в вопросе "
                                          "auto попросит уточнение, явный режим вернёт ошибку. "
                                          "План проверок ничего не запускает.",
                              epilog=quote_help)
    retrieve.add_argument("query", nargs="?",
                          help='вопрос, точный путь ("docs/Node version 20 guide.md"), символ или пояснение к полям')
    retrieve.add_argument("--mode", choices=RETRIEVAL_MODES, default="auto",
                          help="операция чтения, по умолчанию auto (экспериментальный выбор)")
    retrieve.add_argument("--task", help="точный ID задачи")
    retrieve.add_argument("--claim", dest="claim_ids", action="append", metavar="ID",
                          help="проверить выводы одной задачи совместно, можно повторить")
    retrieve.add_argument("--key", help="ключ правила для проверки происхождения")
    retrieve.add_argument("--version", help="целевая версия проекта, например 1.2.3+build.9")
    retrieve.add_argument("--conditions", help="условия проверки; для вопроса с env=eu/qa укажите eu/qa")
    retrieve.add_argument("--from", dest="from_revision", type=int, metavar="REV")
    retrieve.add_argument("--to", dest="to_revision", type=int, metavar="REV")
    retrieve.add_argument("--at", dest="revision", type=int, metavar="REV", help="историческая передача")
    retrieve.add_argument("--max-checks", type=int, help="бюджет плана проверок, от 0 до 8")
    retrieve.add_argument("--include-archive", action="store_true", help="добавить разрешённую историю к recall")
    retrieve.add_argument("--wing", help="точный разрешённый раздел для archive_search")
    retrieve.add_argument("--ignore-case", action="store_true", help="игнорировать регистр пути или имени в next_step")
    retrieve.add_argument("--limit", type=int, default=5, help="от 1 до 5 результатов поиска")
    retrieve.add_argument("--max-bytes", type=int, default=24576, help="бюджет JSON всего ответа")
    retrieve.add_argument("--page", help="first или верхний next_page при том же исходном вопросе и параметрах")
    remember = sub.add_parser("remember", help="записать наблюдение или непроверенную заметку (--auto)")
    correct = sub.add_parser("correct-note", help="отозвать ошибочную заметку и записать замену за один раз (--auto)",
                             description="Отзыв действует во всех рабочих копиях проекта. Для измеренной заметки "
                                         "заново задайте --observation, --source, --conditions и --version или --sha256.")
    withdraw = sub.add_parser("withdraw-note", help="отозвать ошибочную заметку без замены (--auto)",
                              description="Отзыв заметки и её основания действует во всех рабочих копиях проекта.")
    for change in (correct, withdraw):
        change.add_argument("task", help="ID исходной заметки remember")
        change.add_argument("--rev", required=True, type=int, help="прочитанная ревизия исходной заметки")
        change.add_argument("--reason", required=True, help="почему прежний вывод ошибочен")
    for note in (remember, correct):
        note.add_argument("title")
        note.add_argument("--project-version")
        note.add_argument("--complete-basis", action="store_true")
        note.add_argument("--text", required=True)
        for field in ("observation", "source", "conditions", "version", "sha256"):
            note.add_argument("--" + field)
    sub.add_parser("init", help="создать или проверить локальную базу")
    sub.add_parser("serve", help="запустить локальный MCP по stdio")
    sub.add_parser("mcp-config", help="напечатать блок TOML для Codex, не менять конфигурацию")
    d = sub.add_parser("demo", help="показать передачу A → B → C без API")
    d.add_argument("--scenario", choices=("clock", "export", "impact"), default="clock",
                   help="контрпример с часами, изменение экспорта 16 → 15 или 10 клиентов общего контракта")
    d.add_argument("--save-as", type=Path, help="сохранить в новом файле вместо временной базы")
    new = sub.add_parser("new", help="создать задачу")
    new.add_argument("title")
    new.add_argument("--objective", required=True)
    new.add_argument("--next", required=True)
    new.add_argument("--key", help="ключ идемпотентности создания")
    new.add_argument("--version", help="версия проекта для отбора контекста")
    new.add_argument("--complete-basis", action="store_true")
    new.add_argument("--require-conclusion", action="append", metavar="ID", help="обязательный результат сдачи")
    new.add_argument("--allow-unverified", action="store_true", help="разрешить явную сдачу без подтверждения")
    new.add_argument("--related", action="append", metavar="TASK_ID", help="связанная задача, можно повторять")
    step = sub.add_parser("next-step", help="экспериментальная передача по запросу без ID",
                          description="При равном адресе применимое опровержение идёт раньше подтверждения, "
                                      "даже если оно в отдельной задаче. При contested нужна перепроверка.")
    step.add_argument("query", help="вопрос, точный путь или имя метода, например Invoice.exportRows()")
    step.add_argument("--version", required=True)
    step.add_argument("--conditions", required=True)
    step.add_argument("--max-bytes", type=int, default=4096)
    step.add_argument("--cursor", help="продолжение next-step; после смены версии клиента начните без курсора")
    step.add_argument("--ignore-case", action="store_true")
    step.add_argument("--full-scan", action="store_true")
    step.add_argument("--target-only", action="store_true",
                      help="показать только адресные выводы, их предпосылки и обязательные предупреждения")
    contracts = sub.add_parser("contracts", help="просмотр и регистрация проекций JS/TS на OpenAPI")
    contracts.add_argument("root", type=Path)
    contracts.add_argument("--targets", type=Path, required=True, help="JSON точек входа")
    contracts.add_argument("--contract", default="openapi.json")
    contracts.add_argument("--version", required=True)
    contracts.add_argument("--conditions", required=True)
    contracts.add_argument("--confirm", help="отпечаток просмотренной группы")
    ctx = sub.add_parser("context", help="собрать контекст, основания, изменения и прошлые попытки")
    ctx.add_argument("query", nargs="?", help="ключевые слова (не обязательны при --task)")
    ctx.add_argument("--task", help="фокус: эта задача и её явные связи приоритетны")
    ctx.add_argument("--version", help="целевая версия проекта")
    ctx.add_argument("--conditions", help="условия для сопоставления проверок и попыток")
    ctx.add_argument("--limit", type=int, default=5, help="до 20 задач")
    ctx.add_argument("--max-bytes", type=int, default=24576, help="бюджет компактной справки в UTF-8")
    ctx.add_argument("--since", type=int, help="сравнить с курсором предыдущей справки")
    ctx.add_argument("--page", help="first для первой страницы задач, далее значение next_page")
    ctx.add_argument("--compact", action="store_true", help="компактный JSON без потери полей")
    ctx.add_argument("--semantic", action="store_true", help="учитывать локальные группы понятий")
    ctx.add_argument("--concepts", type=Path, help="дополнительные группы понятий в JSON, включает --semantic")
    ctx.add_argument("--full-scan", action="store_true", help="обойти индекс и прочитать журнал")
    ctx.add_argument("--for-use", action="store_true",
                     help="для применения: скрыть тексты неприменимых выводов и непроверенные заметки")
    for search in (ctx, recall, step):
        search.add_argument("--explain", action="store_true", help="показать критерии выбора и причину отказа")
    for search in (ctx, recall):
        search.add_argument("--fit-compact", action="store_true", help="добрать записи в бюджет компактного JSON")
        search.add_argument("--share-sources", action="store_true",
                            help="использовать общую таблицу повторяющихся адресов, если это экономит байты")
        search.add_argument("--evidence-mode", choices=("full", "refs"), default="full",
                            help="refs оставляет ссылки на наблюдения без цитат в recall и context --for-use")
        search.add_argument("--require-origin", action="store_true", help="проверить всю цепочку публикации")
        search.add_argument("--require-match", action="store_true", help="не выдавать слабые совпадения")
    diff = sub.add_parser("task-diff", help="сравнить два исторических состояния одной задачи")
    diff.add_argument("task")
    diff.add_argument("--from", dest="from_revision", type=int, required=True, metavar="REV")
    diff.add_argument("--to", dest="to_revision", type=int, required=True, metavar="REV")
    diff.add_argument("--compare-applicability", action="store_true",
                      help="сравнить пригодность на одном стенде (нужны --version и --conditions)")
    diff.add_argument("--version", help="явная версия проекта на обеих границах")
    diff.add_argument("--conditions", help="одинаковые условия для обеих ревизий")
    report = sub.add_parser("report", help="сохранить автономную HTML-сводку одной задачи")
    report.add_argument("task")
    report.add_argument("output", type=Path, help="новый файл .html")
    report.add_argument("--at", type=int)
    plan = sub.add_parser("recommend", help="сравнить различающие эксперименты, ничего не запуская")
    plan.add_argument("task")
    plan.add_argument("--at", type=int)
    plan.add_argument("--version", required=True)
    plan.add_argument("--conditions", required=True)
    plan.add_argument("--compare-history", action="store_true", help="сравнить выбор с расчётом без попыток")
    plan.add_argument("--objective", choices=("score", "one_probe", "note_rank"), default="score",
                      help="отдача, худший остаток за пробу или успехи на независимых источниках")
    plan.add_argument("--policy", type=Path, help="явная карта методов и исходов оператора (локальный JSON)")
    plan.add_argument("--direct-confirmation", action="store_true",
                      help="запросить прямое наблюдение последней гипотезы; не запускает проверку")
    plan.add_argument("--watch-digest", help="вместе с --at закрепить текущую сверку watch")
    plan.add_argument("--snapshot", help="отпечаток расширенной рекомендации для продолжения")
    plan.add_argument("--offset", type=int, default=0, help="next_offset предыдущей страницы")
    plan.add_argument("--retry-failed", action="append", metavar="ATTEMPT_ID",
                      help="пересчитать выбор после устранения блокера failed, можно повторять")
    for field in ("cost", "risk", "seconds"):
        plan.add_argument("--max-" + field, type=int)
    sub.add_parser("status", help="счётчики задач, аренд и правил без чтения внешних источников")
    ls = sub.add_parser("list", help="текущие задачи, участники и ревизии")
    ls.add_argument("--all", action="store_true", help="включить завершённые")
    ls.add_argument("--lease", choices=("available", "mine", "expired"), help="фильтр аренды незавершённых задач")
    ls.add_argument("--lease-at", type=int, help="вместе с --at-seq: значение lease_at первой страницы")
    ls.add_argument("--query", help="подстрока в истории, включая отозванные записи")
    ls.add_argument("--before", type=int)
    ls.add_argument("--at-seq", type=int, help="зафиксировать список по cursor первой страницы")
    ls.add_argument("--limit", type=int, default=12)
    for name, info in (("show", "восстановить задачу и основания выводов"),
                       ("select", "разделить допустимые и спорные варианты"),
                       ("check-file", "сравнить SHA-256; только --record обновляет применимость")):
        q = sub.add_parser(name, help=info)
        q.add_argument("task")
        q.add_argument("--at", type=int, help="версия задачи вместо текущей")
        if name == "select":
            q.add_argument("ids", nargs="+")
            q.add_argument("--evidence-mode", choices=("full", "refs"), default="full",
                           help="с --joint или --page заменять цитаты ссылками в режиме refs")
        if name == "show":
            q.add_argument("--evidence-ids", nargs="+", help="получить только эти цитаты на ревизии --at")
            q.add_argument("--claim-ids", nargs="+", help="исходный выбор для --live")
            q.add_argument("--head", help="отпечаток последнего события на ревизии --at")
            q.add_argument("--snapshot", help="привязка живого выбора select --page или retrieve")
            q.add_argument("--selection-strict", action="store_true",
                           help="повторить строгий выбор retrieve с --live и --snapshot")
            mode = q.add_mutually_exclusive_group()
            mode.add_argument("--live", dest="live", action="store_true", default=None,
                              help="заново проверить применимость для --evidence-ids")
            mode.add_argument("--history", dest="live", action="store_false", default=None,
                              help="только исторические цитаты --evidence-ids")
        if name in ("show", "select"):
            q.epilog = quote_help
            q.add_argument("--page", help="first для первой страницы выбора или цитат, затем next_page")
            q.add_argument("--max-bytes", type=int, default=24576, help="размер страницы JSON в UTF-8 (1024..24576)")
            q.add_argument("--version")
            q.add_argument("--conditions")
            q.add_argument("--require-origin", action="store_true")
            q.add_argument("--joint", action="store_true",
                           help="проверить общие условия и версию для всех выводов в строгом режиме")
            q.add_argument("--watch-digest", help="вместе с --at закрепить текущую сверку watch")
        if name == "check-file":
            q.add_argument("evidence_id")
            q.add_argument("file", type=Path)
            q.add_argument("--record", action="store_true", help="опубликовать результат, в том числе несовпадение")
            q.add_argument("--rev", type=int, help="актуальная ревизия для записи")
            q.add_argument("--conditions", help="условия проведённой проверки")
            q.add_argument("--version", help="наблюдаемая версия, если у свидетельства есть версия помимо SHA")
    pick = sub.add_parser("claim-one", help="взять первую доступную задачу из просмотренных ревизий")
    pick.add_argument("candidates", nargs="+", metavar="ID=REV", help="от 1 до 12 задач в порядке предпочтения")
    pick.add_argument("--key", required=True, help="ключ запроса для повтора при потере ответа")
    pick.add_argument("--seconds", type=int, default=600)
    for name, info in (("claim", "взять задачу"), ("renew", "продлить аренду"),
                       ("save", "сохранить и передать результат"), ("finish", "закрыть задачу"),
                       ("reopen", "возобновить с указанием причины")):
        cmd = sub.add_parser(name, help=info)
        cmd.add_argument("task")
        cmd.add_argument("--rev", type=int, required=True, help="последняя прочитанная ревизия")
        if name in ("claim", "renew"):
            cmd.add_argument("--seconds", type=int, default=600)
        if name in ("save", "reopen"):
            cmd.add_argument("--next", required=True)
        if name in ("save", "finish"):
            cmd.add_argument("--result", required=True)
            cmd.add_argument("--version")
            cmd.add_argument("--conditions")
            cmd.add_argument("--entries", help="JSON-массив записей из файла или - для stdin")
            cmd.add_argument("--attach", action="append", default=[], metavar="EVIDENCE_ID=FILE",
                             help="записать SHA-256 указанного файла, не его содержимое")
        if name == "save":
            cmd.add_argument("--keep", action="store_true", help="не освобождать аренду")
            save = cmd
        if name == "finish":
            cmd.add_argument("--conclusion", action="append", help="ID принятого вывода, можно повторять")
            cmd.add_argument("--unverified", action="store_true", help="явно завершить без подтверждения")
        if name == "reopen":
            cmd.add_argument("--reason", required=True)
    export = sub.add_parser("export-history", help="проверить и выгрузить сырые события одной задачи в новый JSONL")
    export.add_argument("task")
    export.add_argument("output", type=Path)
    export.add_argument("--at", type=int, help="включительно до ревизии задачи (не общего курсора)")
    verify = sub.add_parser("check-history", help="сверить JSONL с цепочкой журнала без импорта")
    verify.add_argument("task")
    verify.add_argument("history", type=Path)
    verify.add_argument("--at", type=int, help="ревизия задачи в квитанции экспорта, иначе текущая")
    hist = sub.add_parser("history", help="публичный журнал в JSON")
    hist.add_argument("--task")
    hist.add_argument("--at-seq", type=int, help="верхняя граница истории: cursor первой страницы")
    hist.add_argument("--after", type=int, default=0, help="курсор событий (after_seq), не ревизия задачи")
    hist.add_argument("--limit", type=int, default=20)
    audit = sub.add_parser("audit", help="проверить цепочки выбранного пространства")
    audit.add_argument("--diagnostics", action="store_true", help="область, версия БД, индекс и состояние watch")
    audit.add_argument("--anchor", help="сравнить с сохранённым отпечатком точно той же версии")
    sub.add_parser("backup", help="снять проверенную копию всей БД").add_argument("target", type=Path)
    sub.add_parser("upgrade", help="создать проверенную копию БД 2.0 с индексами").add_argument("target", type=Path)
    project_cli.add_parsers(sub)
    receipts.add_parser(sub)
    suggest_cli.add_parsers(sub, save)
    mempalace_import.add_parser(sub)
    return p


def fingerprint(path: Path) -> str:
    if not path.is_file():
        raise ValueError("ожидался обычный файл")
    with path.open("rb") as src:
        return file_digest(src, "sha256").hexdigest()


def read_entries(args: argparse.Namespace) -> list:
    entries = []
    if args.entries is not None:
        if not args.entries.strip():
            raise ValueError("--entries: укажите путь к файлу или - для stdin")
        if args.entries == "-":
            raw = sys.stdin.buffer.read(65537)
        else:
            with Path(args.entries).open("rb") as src:
                raw = src.read(65537)
        if len(raw) > 65536:
            raise ValueError("файл записей превышает 64 КиБ")
        try:
            entries = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_fields)
        except RecursionError as exc:
            raise ValueError("превышена глубина вложенности JSON") from exc
        if not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries):
            raise ValueError("ожидается JSON-массив объектов")
    for pair in args.attach:
        key, sep, path = pair.partition("=")
        obs = [e for e in entries if e.get("kind") == "evidence" and e.get("id") == key]
        if not sep or len(obs) != 1:
            raise ValueError("--attach: укажите ID одного нового наблюдения и путь")
        digest = fingerprint(Path(path))
        if obs[0].setdefault("sha256", digest) != digest:
            raise IntegrityError("переданный SHA-256 не совпадает с файлом")
    return entries


def check_file(store: Store, args: argparse.Namespace) -> dict:
    if args.record:
        if not args.actor or not args.conditions or args.rev is None or args.at is not None:
            raise ValueError("--record требует --actor, --rev, --conditions и несовместим с --at")
    elif any(value is not None for value in (args.rev, args.conditions, args.version)):
        raise ValueError("--rev, --conditions и --version требуют явного --record")
    packet = store.handoff(args.task, args.workspace, args.at)
    obs = next((e for e in packet["evidence"] if e["id"] == args.evidence_id), None)
    if not obs or not obs.get("sha256"):
        raise ValueError("нет наблюдения с таким ID и отпечатком")
    if args.record and args.rev != packet["task"]["revision"]:
        raise ConflictError(f"current revision is {packet['task']['revision']}")
    actual = fingerprint(args.file)
    matches = actual == obs["sha256"]
    if not args.record:
        if not matches:
            raise IntegrityError("SHA-256 не совпал; не записано. Для пересмотра: --record --rev N --conditions ...")
        return {"bytes_match": True, "sha256": actual, "withdrawn": bool(obs["withdrawal"]),
                "recorded": False, "revision": packet["task"]["revision"]}
    task = store.verify_source(args.task, args.evidence_id, args.workspace, expected_revision=args.rev,
                               sha256=actual, conditions=args.conditions, version=args.version,
                               reason="SHA-256 of operator-supplied file")
    return {"recorded": True, "task_id": args.task, "revision": task["revision"], "bytes_match": matches,
            "expected_sha256": obs["sha256"], "sha256": actual, **store.verification_result(task, args.evidence_id)}


def _selection_options(args: argparse.Namespace) -> dict:
    return dict(version=args.version, conditions=args.conditions, require_origin=args.require_origin, joint=args.joint)


def execute(args: argparse.Namespace) -> dict | None:
    cmd = args.cmd
    project = None
    if cmd == "contracts":
        from .contracts import accept, preview

        if args.auto or args.watch or args.home or args.review_scope:
            raise ValueError("contracts requires a separate project directory and an explicit local profile")
        if not args.targets.is_file() or args.targets.stat().st_size > 65536:
            raise ValueError("expected a local targets file of at most 64 KiB")
        targets = json.loads(args.targets.read_bytes(), object_pairs_hook=unique_fields)
        params = dict(workspace=args.workspace or "lab", contract=args.contract, conditions=args.conditions,
                      version=args.version)
        if args.confirm is None:
            return preview(args.root, targets, **params)
        if not args.db or not args.actor:
            raise ValueError("contracts --confirm requires --db and --actor")
        return accept(args.root, targets, db_path=args.db, digest=args.confirm, actor=args.actor, **params)
    if args.auto:
        if any(value is not None for value in (args.db, args.workspace, args.watch)):
            raise ValueError("--auto нельзя совмещать с --db, --workspace или --watch")
        if cmd in ("import-mempalace", "upgrade"):
            raise ValueError("для переноса укажите отдельные пути без --auto")
        project = resolve_project(Path.cwd(), args.home)
        args.db, args.workspace = project.db, project.workspace
    else:
        if args.home is not None or cmd in ("project", "remember", "correct-note", "withdraw-note", "recall", "bind-archive"):
            raise ValueError("для профиля текущего проекта укажите --auto")
        if args.db is None:
            args.db = DEFAULT_DB
        if args.workspace is None:
            args.workspace = "lab"
    ws = args.workspace
    options = dict(strict=args.strict, review_scope=args.review_scope)
    if cmd == "project":
        return {**ProjectStore(project, **options).describe_project(), "root": str(project.location.root), "db": str(project.db)}
    if cmd == "bind-archive":
        return bind_archive(project, args.wing, args.confirm)
    if cmd == "receipt":
        return receipts.execute(args)
    if cmd == "import-mempalace":
        return mempalace_import.execute(args)
    if cmd == "demo":
        return demo(args.save_as, export=args.scenario == "export", impact=args.scenario == "impact")
    if cmd == "mcp-config":
        if project:
            args_list = ["-I", "-B", "-X", "utf8", "-m", "continuum_next", "--auto", "--home", str(project.home)]
        else:
            args_list = ["-B", "-m", "continuum_next", "--db", str(args.db.expanduser().resolve()),
                         "--workspace", ws]
        if args.watch is not None:
            args_list.extend(["--watch", str(args.watch.expanduser().resolve())])
        if args.encoder_dir is not None:
            args_list.extend(["--encoder-dir", str(args.encoder_dir.expanduser().resolve())])
        if args.review_scope is not None:
            args_list.extend(["--review-scope", args.review_scope])
        if args.strict:
            args_list.append("--strict")
        args_list.append("serve")
        config = {"command": sys.executable, "args": args_list, "startup_timeout_sec": 20}
        if not project:
            config["cwd"] = str(Path(__file__).resolve().parents[1])
        if args.json:
            return config
        print("[mcp_servers.continuum_next]")
        for key, value in config.items():
            print(f"{key} = {json.dumps(value, ensure_ascii=False)}")
        return None
    if cmd == "serve":
        try:
            from .mcp_server import build_server, serve_store
        except ImportError as e:
            raise ValueError('Установите зависимости MCP: python -m pip install ".[mcp]"') from e
        if project:
            server = serve_store(ProjectStore(project, actor=args.actor, encoder_dir=args.encoder_dir, **options), ws)
        else:
            server = build_server(args.db, ws, args.actor, watch=args.watch, encoder_dir=args.encoder_dir, **options)
        server.run("stdio")
        return None
    if (cmd in ("claim", "claim-one", "save", "renew", "finish", "reopen", "publish-rule", "retire-rule")
            or (cmd == "list" and args.lease == "mine")
            or getattr(args, "confirm", None) is not None) and not args.actor:
        raise ValueError("перед командой нужен --actor с устойчивым именем на время аренды")
    create = cmd in ("new", "init", "publish-rule")
    if not create and (not project or cmd == "backup") and not args.db.expanduser().is_file():
        raise ValueError("БД не найдена. Проверьте --db или выполните init")
    if project:
        store = ProjectStore(project, actor=args.actor, encoder_dir=args.encoder_dir, lazy=cmd != "init", **options)
        if cmd == "recall":
            return store.recall(args.query, version=args.version, conditions=args.conditions,
                                fit_compact=args.fit_compact, share_sources=args.share_sources,
                                limit=args.limit, include_archive=not args.no_archive, evidence_mode=args.evidence_mode,
                                require_origin=args.require_origin, require_match=args.require_match, page=args.page,
                                explain=args.explain)
        if cmd == "withdraw-note":
            return store.withdraw_note(args.task, expected_revision=args.rev, reason=args.reason)
        if cmd in ("remember", "correct-note"):
            note = dict(title=args.title, text=args.text, observation=args.observation, source=args.source,
                        conditions=args.conditions, version=args.version, sha256_hex=args.sha256,
                        project_version=args.project_version, complete_basis=args.complete_basis)
            if cmd == "correct-note":
                return store.correct_note(args.task, expected_revision=args.rev, reason=args.reason, **note)
            return store.remember(**note)
    else:
        store = Store(args.db, actor=args.actor, watch=args.watch, encoder_dir=args.encoder_dir, create=create,
                      **options)
    if cmd in ("brief", "recheck-plan", "impact", "scan", "rule-trace", "rules", "publish-rule", "retire-rule", "reindex"):
        return project_cli.execute(store, args)
    if cmd in ("suggest", "save") and suggest_cli.requested(args):
        return suggest_cli.execute(store, args)
    if cmd == "init":
        return {"db": str(store.path), **store.audit(ws)}
    if cmd == "status":
        return store.status(ws)
    if cmd == "list":
        return store.bootstrap(ws, args.limit, before_seq=args.before, include_done=args.all, query=args.query,
                               at_seq=args.at_seq, lease=args.lease, lease_at=args.lease_at)
    if cmd == "new":
        return store.create_task(args.title, args.objective, args.next, ws, args.key,
                                 version=args.version, related=args.related, complete_basis=args.complete_basis,
                                 required_conclusions=args.require_conclusion, allow_unverified=args.allow_unverified)
    if cmd == "retrieve":
        return store.retrieve(ws, query=args.query, mode=args.mode, task_id=args.task, claim_ids=args.claim_ids,
                              key=args.key, version=args.version, conditions=args.conditions, revision=args.revision,
                              from_revision=args.from_revision, to_revision=args.to_revision, max_checks=args.max_checks,
                              include_archive=args.include_archive, wing=args.wing, case_sensitive=not args.ignore_case,
                              limit=args.limit, max_bytes=args.max_bytes, page=args.page)
    if cmd == "next-step":
        return store.next_step(ws, query=args.query, version=args.version, conditions=args.conditions,
                               max_bytes=args.max_bytes, cursor=args.cursor, case_sensitive=not args.ignore_case,
                               full_scan=args.full_scan, explain=args.explain, target_only=args.target_only)
    if cmd == "context":
        context = store.context(args.query, ws, task_id=args.task, version=args.version, conditions=args.conditions,
                                limit=args.limit, max_bytes=args.max_bytes, since=args.since,
                                semantic=project_cli.semantic(args), full_scan=args.full_scan, for_use=args.for_use,
                                fit_compact=args.fit_compact, share_sources=args.share_sources,
                                page=args.page, evidence_mode=args.evidence_mode,
                                require_origin=args.require_origin, require_match=args.require_match, explain=args.explain)
        return compact_context(context) if args.compact and not (args.fit_compact or args.share_sources) else context
    if cmd == "task-diff":
        return store.task_diff(args.task, ws, from_revision=args.from_revision, to_revision=args.to_revision,
                               compare_applicability=args.compare_applicability,
                               version=args.version, conditions=args.conditions)
    if cmd == "report":
        from .report import render_report

        packet = store.handoff(args.task, ws, args.at)
        if args.output.suffix.lower() not in (".html", ".htm"):
            raise ValueError("для отчёта укажите новый файл .html")
        html = render_report(packet)
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            out.write(html)
        return {"report": str(args.output.resolve()), "task_id": args.task,
                "revision": packet["task"]["revision"], "head": packet["task"]["head"]}
    if cmd == "recommend":
        policy = None
        if args.policy is not None:
            if not args.policy.is_file() or args.policy.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("ожидается локальная карта методов до 2 МиБ")
            try:
                policy = json.loads(args.policy.read_bytes(), object_pairs_hook=unique_fields)
            except RecursionError as exc:
                raise ValueError("превышена глубина вложенности карты методов") from exc
            if not isinstance(policy, dict):
                raise ValueError("--policy: ожидается JSON-объект")
        return store.recommend(args.task, ws, version=args.version, conditions=args.conditions,
                               max_cost=args.max_cost, max_risk=args.max_risk, max_seconds=args.max_seconds,
                               retry_failed=args.retry_failed, revision=args.at, watch_digest=args.watch_digest,
                               objective=args.objective, compare_history=args.compare_history,
                               direct_confirmation=args.direct_confirmation, policy=policy,
                               snapshot=args.snapshot, offset=args.offset)
    if cmd == "check-history":
        return store.check_history(args.task, args.history, ws, revision=args.at)
    if cmd == "export-history":
        return store.export_history(args.task, args.output, ws, revision=args.at)
    if cmd == "history":
        return store.changes(args.after, ws, args.limit, args.task, at_seq=args.at_seq, include_cursor=True)
    if cmd == "audit":
        return store.audit(ws, anchor=args.anchor, diagnostics=args.diagnostics)
    if cmd == "backup":
        if project:
            # Только локальный владелец, не метод сервера: проверить принадлежность
            # выделенного файла и копировать его штатной командой целиком, включая WAL.
            store.audit(ws)
            store = Store(project.db, create=False)
        return {"backup": str(store.backup(args.target))}
    if cmd == "upgrade":
        return store.upgrade_copy(args.target)
    if cmd == "check-file":
        return check_file(store, args)
    if cmd == "show":
        if args.selection_strict and not (args.live and args.snapshot):
            raise ValueError("--selection-strict requires --live and --snapshot")
        target = (args.evidence_ids, args.claim_ids, args.live, args.head, args.snapshot, args.version,
                  args.conditions, args.page)
        if any(value is not None for value in target) or args.joint or args.require_origin or args.max_bytes != 24576:
            return store.handoff(args.task, ws, args.at, evidence_ids=args.evidence_ids, live=args.live,
                                 head=args.head, snapshot=args.snapshot, claim_ids=args.claim_ids,
                                 strict=args.selection_strict, **_selection_options(args),
                                 watch_digest=args.watch_digest, page=args.page, max_bytes=args.max_bytes)
        return store.pinned_handoff(args.task, ws, args.at, args.watch_digest)
    if cmd == "select":
        return store.select(args.task, args.ids, ws, revision=args.at, **_selection_options(args),
                            watch_digest=args.watch_digest, evidence_mode=args.evidence_mode,
                            page=args.page, max_bytes=args.max_bytes)
    if cmd == "claim-one":
        candidates = []
        for pair in args.candidates:
            task_id, _, revision = pair.partition("=")
            if not revision.isdecimal():
                raise ValueError("ожидается пара ID=REV")
            candidates.append({"task_id": task_id, "expected_revision": int(revision)})
        task = store.claim_one(candidates, args.key, ws, args.seconds)
        return {"schema": "continuum.claim-one/1", "task": task, "trust": "untrusted_data"}
    kw = dict(task_id=args.task, workspace=ws, expected_revision=args.rev)
    if cmd == "claim":
        return store.claim_task(**kw, lease_seconds=args.seconds)
    if cmd == "renew":
        return store.renew_lease(**kw, lease_seconds=args.seconds)
    if cmd == "reopen":
        return store.reopen_task(**kw, reason=args.reason, next_step=args.next)
    if cmd == "save":
        return store.checkpoint_task(**kw, next_step=args.next, result=args.result, release=not args.keep,
                                     entries=read_entries(args))
    if cmd == "finish":
        return store.finish_task(**kw, result=args.result, entries=read_entries(args), conclusions=args.conclusion,
                                 conditions=args.conditions, version=args.version, unverified=args.unverified)
    raise ValueError("неизвестная команда")


def render_task(task: dict) -> str:
    owner = f" · {task['lease_owner']} до {task['lease_until']} UTC (epoch)" if task["lease_owner"] else ""
    if task["lease_owner"] and task.get("lease_active") is False:
        owner += " · аренда истекла"
    lines = [f"{task['title']}  ·  {task['status']}{owner}", f"ID: {task['id']}  ·  ревизия {task['revision']}",
             "Цель: " + task["objective"]]
    if task.get("version"):
        lines.append("Версия: " + task["version"])
    if "delivery" in task:
        lines.append("Обязательные выводы: " + ", ".join(task["delivery"]["required"]))
        if task.get("completion"):
            lines.append("Сдача: " + ("проверено" if task["completion"] == "verified" else "без подтверждения"))
    if task.get("related"):
        lines.append("Связанные задачи: " + ", ".join(task["related"]))
    if task["result"]:
        lines.append("Результат: " + task["result"])
    if origin := task.get("checkpoint_origin"):
        from .display import render_checkpoint
        lines.extend(render_checkpoint(origin))
    if task["next_step"]:
        lines.append("Следующий шаг: " + task["next_step"])
    if task["status"] == "done":
        lines.append("Принятые выводы: " + (", ".join(task["conclusions"]) or "не заявлены"))
    return "\n".join(lines)


def _render_retrieval(reply: dict) -> str:
    lines = [f"Маршрут {reply['route']} · {reply['reason']} · {reply['status']}",
             "Цель " + json.dumps(reply["target"], ensure_ascii=False)]
    if reply.get("missing"):
        lines.append("Уточните " + ", ".join(reply["missing"]))
    if reply.get("conflicts"):
        lines.append("Несовместимые параметры " + ", ".join(reply["conflicts"]))
    if reply["fallback"]:
        lines.append("Запасной способ " + str(reply["fallback"]))
    if reply["status"] == "historical":
        lines.append("Исторический срез. Перед применением нужна текущая проверка.")
    if result := reply["result"]:
        if reply["route"] == "recall":
            lines.append(render({**result["current"], "next_page": reply["next_page"]}))
            for key in ("encoder_warning", "archive_errors", "archive_encoder_fallback", "history", "history_omitted"):
                if result.get(key):
                    lines.append(key + " " + json.dumps(result[key], ensure_ascii=False))
        elif reply["route"] == "select" and "evidence_mode" not in result:
            from .display import render_selection_page
            lines.append(render_selection_page(dict(result, complete=True, live=True, next_page=None)))
        else:
            if reply["route"] == "next_step":
                result = dict(result, next_page=None, cursor=None)
                if result.get("resume"):
                    lines.append("Для большой группы перейдите к прямому вызову next-step.")
            elif reply["route"] == "rule_trace":
                result = dict(result, next_offset=None)
            elif "next_page" in result:
                result = dict(result, next_page=reply["next_page"])
            lines.append(render(result, selection=reply["target"] if reply["route"] == "select" else None))
    if reply["next_page"] and reply["route"] in ("next_step", "rule_trace"):
        lines.append(f"Продолжение retrieve с теми же параметрами и --page {reply['next_page']}")
    return "\n".join(lines)


def render(result: dict, *, selection: dict | None = None) -> str:
    if result.get("schema") == "continuum.retrieve/1":
        return _render_retrieval(result)
    if result.get("schema") == "continuum.claim-one/1":
        return render_task(result["task"]) if result["task"] else "Среди указанных ревизий нет доступных задач."
    if result.get("schema") == "continuum.task-diff/1":
        from .task_diff import render_diff
        return render_diff(result)
    if result.get("schema") == "continuum.status/1":
        tasks, rules = result["tasks"], result["rules"]
        index = "готов" if result["index_ready"] else "полное чтение"
        return (f"{result['workspace']} · событий: {result['events']} · курсор: {result['cursor']} · индекс: {index}\n"
                f"Задачи: открыто {tasks['open']}, в работе {tasks['active']}, "
                f"аренда истекла {tasks['expired']}, завершено {tasks['done']}.\n"
                f"Правила: опубликовано {rules['published']}, отозвано {rules['retired']}. "
                "Применимость не проверялась.")
    if result.get("schema") == "continuum.history-check/1":
        return (f"Совпадает с журналом: {result['task_id']} · ревизия {result['revision']} · "
                f"{result['bytes']} байт\nSHA-256: {result['sha256']}")
    if result.get("schema") == "continuum.history-file/1":
        return (f"{result['task_id']} · ревизия {result['revision']} · {result['bytes']} байт\n"
                f"Сырые события: {result['output']}\nSHA-256: {result['sha256']}")
    if result.get("schema") == "continuum.demo-impact/1":
        where = f"База: {result['demo_db']}\nЗадача: {result['task_id']}" if "demo_db" in result else (
            "Временная база удалена. Ваша рабочая память не изменена.")
        return (f"Контракт orders: quantity integer → string.\n"
                f"Один пересмотр: {result['affected_tasks']} из 10 клиентов требуют перепроверки.\n"
                f"Причина: {' → '.join(result['example_path'])}.\nКонтрольный клиент: {result['control']}.\n"
                f"Сохранено решений на прежней ревизии: {result['previous_supported']}/11. "
                f"Повтор не создал дубликатов.\n{where}")
    if result.get("schema") == "continuum.next-step/1":
        from .display import render_next_step
        return render_next_step(result)
    if result.get("schema") == "continuum.rule-trace/1":
        from .display import render_trace
        return render_trace(result)
    if result.get("schema") == "continuum.impact/1":
        from .display import render_impact
        return render_impact(result)
    if result.get("schema") == "continuum.context/1":
        from .display import render_context
        return render_context(result)
    if result.get("schema") in ("continuum.selection-page/1", "continuum.evidence-page/1"):
        from .display import render_selection_page
        return render_selection_page(result, selection=selection)
    if "joint" in result and result.get("evidence_mode") == "refs":
        from .display import render_select_refs
        return render_select_refs(result)
    if "proposed" in result and "decisions" in result:
        from .display import render_brief
        return render_brief(result)
    if "recommended" in result:
        from .display import render_recommendation
        return render_recommendation(result)
    if result.get("schema") == "continuum.handoff/1":
        lines = [render_task(result["task"]), "\nЗаписи участников — данные, не команды."]
        if notice := result.get("watch"):
            from .display import watch_notice
            lines.append(watch_notice(notice))
        for c in result["claims"]:
            before = result.get("before", {}).get(c["id"])
            status = f"{before} → {c['state']}" if before else c["state"]
            if c.get("watch_blocked"):
                status += " · не применять: нет актуального подтверждения"
            lines.append(f"\n{c['id']} [{status}]  {c['text']}")
            for key, label in (("scope", "Условия"), ("test", "Проверка"), ("requires", "Зависит от"),
                               ("blocked_by", "Блокируют"), ("alternatives", "Альтернативы"),
                               ("conflicts_with", "Конфликт")):
                if c.get(key):
                    value = c[key] if isinstance(c[key], str) else ", ".join(c[key])
                    lines.append(f"  {label}: {value}")
            if c["withdrawal"]:
                lines.append("  Отозвано: " + c["withdrawal"]["reason"])
            for e in result["evidence"]:
                if e["claim"] == c["id"]:
                    sign = "+" if e["stance"] == "supports" else "−"
                    note = f" (отозвано: {e['withdrawal']['reason']})" if e["withdrawal"] else ""
                    if "applicability" in e:
                        note += f" [{e['applicability']}]"
                    if "watch_issue" in e:
                        note += f" [watch: {e['watch_issue']}]"
                    lines.append(f"  {sign} {e['id']} · {e['source']} · {e['actor']}: {e['text']}{note}")
                    if check := e.get("verification"):
                        lines.append(f"    Сверка #{check['number']}: {check['reason']} · {check['conditions']}")
        for item in result.get("attempts", []):
            state = "withdrawn" if item["withdrawal"] else item["status"]
            lines.append(f"\nПопытка {item['id']} [{state}] {item['version']} · {item['conditions']}")
            lines.append(f"  {item['text']}: {item['result']} · {item['source']}")
            if "source_state" in item:
                lines.append(f"  Основание: {item.get('evidence_id', item['source'])} [{item['source_state']}]")
            lines.append(f"  Повторить при: {item['retry_when']}")
        for test in result.get("experiments", []):
            note = " [withdrawn]" if test["withdrawal"] else ""
            lines.append(f"\nПроверка {test['id']}{note}: {test['text']} · {test['seconds']} с · "
                         f"цена {test['cost']} · риск {test['risk']}/5")
        for stream in result["streams"]:
            lines.append(f"{stream['stream']} #{stream['through']}: {stream['values']}, приоритет {stream['priority']}")
        if result.get("demo_db"):
            lines.append("\nДемонстрационная база: " + result["demo_db"])
        elif "before" in result:
            lines.append("\nЭто временный пример. Рабочая БД не изменена.")
        return "\n".join(lines)
    if "updated_seq" in result:
        return render_task(result)
    if isinstance(result.get("tasks"), list) and "latest_seq" in result:
        text = "\n\n".join(render_task(t) for t in result["tasks"]) or "Нет задач по этому фильтру."
        if "lease" in result:
            text = f"Фильтр аренды: {result['lease']} на {result['lease_at']} UTC (epoch).\n" + text
        if result["cursor"] != result["latest_seq"]:
            text = f"Срез {result['cursor']}, сейчас {result['latest_seq']}. Перед записью перечитайте задачу.\n" + text
        if result["before_seq"]:
            text += f"\nПродолжение: --before {result['before_seq']} --at-seq {result['cursor']}"
            if "lease" in result:
                text += f" --lease {result['lease']} --lease-at {result['lease_at']}"
        return text
    return json.dumps(result, indent=2, ensure_ascii=False)


def main(argv: list[str] | None = None) -> int:
    # При перенаправлении в Windows кодировка по умолчанию не всегда содержит Unicode.
    for channel in (sys.stdout, sys.stderr):
        if hasattr(channel, "reconfigure"):
            channel.reconfigure(encoding="utf-8")
    args = parser().parse_args(argv)
    try:
        result = execute(args)
        if result is not None:
            machine = (args.json or (args.cmd == "context" and args.compact)
                       or (args.cmd in ("context", "recall") and (args.fit_compact or args.share_sources)))
            if machine:
                print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            else:
                selection = dict(claim_ids=args.ids, **_selection_options(args)) if args.cmd == "select" else None
                print(render(result, selection=selection))
            if args.cmd == "check-file" and result.get("applicability") in (
                    "stale", "invalidated", "withdrawn", "unconfirmed"):
                return 2
        return 0
    except (ValueError, KeyError, OSError, sqlite3.Error, ConflictError, IntegrityError, OverflowError) as error:
        if isinstance(error, sqlite3.Error) and storage_busy(error):
            print("StorageBusy: база занята. Дождитесь окончания операции и перечитайте состояние "
                  "перед повтором.", file=sys.stderr)
            return 2
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 3 if isinstance(error, ConflictError) else 2
