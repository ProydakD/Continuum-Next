"""Интерфейс общих оснований и правил. Массовое изменение требует отпечатка просмотра."""
from __future__ import annotations

import json
from pathlib import Path

from .ledger import unique_fields
from .rules import KINDS


def add_parsers(sub) -> None:
    p = sub.add_parser("impact", help="найти решения по версии источника; по умолчанию без записи")
    p.add_argument("source")
    p.add_argument("--conditions", required=True, help="окружение проведённой сверки")
    p.add_argument("--reason", required=True)
    for field in ("version", "sha256"):
        p.add_argument("--" + field, help="новое наблюдаемое значение")
        p.add_argument("--previous-" + field, help="ограничить область конкретным старым значением")
    scan = sub.add_parser("scan", help="сверить разрешённые источники из --watch")
    for item in (p, scan):
        item.add_argument("--confirm", metavar="DIGEST", help="применить в точности просмотренный пересмотр")
    index = sub.add_parser("reindex", help="восстановить поисковый индекс пространства из проверенного журнала")
    index.add_argument("--staged", action="store_true", help="подготовить индекс в TEMP до блокировки записи")

    trace = sub.add_parser("rule-trace", help="сравнить закреплённое основание правила с текущими записями")
    trace.add_argument("key")
    trace.add_argument("--version", required=True)
    trace.add_argument("--conditions", required=True)
    trace.add_argument("--rev", type=int, help="ожидаемая текущая ревизия публикации")
    trace.add_argument("--max-bytes", type=int, help="включить страницы по 1024…24576 байт")
    trace.add_argument("--offset", type=int, help="продолжить с next_offset")
    trace.add_argument("--digest", help="отпечаток первой страницы трассы")
    ls = sub.add_parser("rules", help="показать правила проекта или историю одного ключа")
    plan = sub.add_parser("recheck-plan", help="объединить эквивалентные проверки задач и правил без запуска")
    plan.add_argument("--max-checks", type=int, help="оптимальный набор до K проверок, от 0 до 8")
    brief = sub.add_parser("brief", help="экспериментальная сводка для новой сессии")
    brief.add_argument("task")
    brief.add_argument("--max-bytes", type=int, default=8192)
    brief.add_argument("--require-origin", action="store_true", help="проверить всю цепочку публикации")
    for parser in (plan, brief, ls):
        parser.add_argument("--version")
        parser.add_argument("--conditions")
    ls.add_argument("key", nargs="?")
    ls.add_argument("--scope", help="точная область правила")
    ls.add_argument("--with-origin", action="store_true", help="сверить цепочки для --version и --conditions")
    ls.add_argument("--history", action="store_true", help="включая прежние редакции и отзыв")
    ls.add_argument("--limit", type=int, default=20)
    ls.add_argument("--before", type=int)
    ls.add_argument("--digest", help="закрепить снимок первой страницы правил")
    publish = sub.add_parser("publish-rule", help="принять или заменить правило проекта")
    retire = sub.add_parser("retire-rule", help="отменить правило с сохранением истории")
    for item in (publish, retire):
        item.add_argument("key")
        item.add_argument("--rev", type=int, required=True, help="0 для нового правила, иначе текущая ревизия")
        item.add_argument("--reason", required=True)
    publish.add_argument("--kind", choices=KINDS, required=True)
    for name in ("text", "scope", "source", "conditions"):
        publish.add_argument("--" + name, required=True)
    publish.add_argument("--version", help="версия первичного источника")
    publish.add_argument("--sha256", help="отпечаток первичного источника")
    publish.add_argument("--project-version")
    publish.add_argument("--complete-basis", action="store_true")
    publish.add_argument("--origin-task")
    publish.add_argument("--origin-evidence")
    publish.add_argument("--require-origin", action="store_true", help="потребовать живую цепочку подтверждений")


def semantic(args) -> bool | list[list[str]]:
    if args.concepts is None:
        return args.semantic
    path = Path(args.concepts)
    if not path.is_file():
        raise ValueError("--concepts: ожидается файл с массивом групп")
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("--concepts: лимит 64 КиБ")
    try:
        concepts = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_fields)
    except RecursionError as exc:
        raise ValueError("--concepts: превышена глубина JSON") from exc
    if not isinstance(concepts, list):
        raise ValueError("--concepts: ожидается массив групп")
    return concepts


def execute(store, args) -> dict:
    ws = args.workspace
    if args.cmd == "brief":
        return store.brief(args.task, ws, conditions=args.conditions, version=args.version, max_bytes=args.max_bytes,
                           require_origin=args.require_origin)
    if args.cmd == "recheck-plan":
        return store.recheck_plan(ws, conditions=args.conditions, version=args.version, max_checks=args.max_checks)
    if args.cmd == "reindex":
        return store.rebuild_index(ws, staged=args.staged)
    if args.cmd == "rule-trace":
        return store.rule_trace(args.key, ws, version=args.version, conditions=args.conditions,
                                revision=args.rev, offset=args.offset, digest=args.digest, max_bytes=args.max_bytes)
    if args.cmd == "rules":
        return store.project_rules(ws, key=args.key, scope=args.scope, history=args.history,
                                   limit=args.limit, before_seq=args.before, digest=args.digest, with_origin=args.with_origin,
                                   version=args.version, conditions=args.conditions)
    if args.cmd == "publish-rule":
        return store.publish_rule(args.key, args.text, ws, kind=args.kind, scope=args.scope,
                                  reason=args.reason, source=args.source, conditions=args.conditions,
                                  version=args.version, sha256=args.sha256, expected_revision=args.rev,
                                  origin_task=args.origin_task, origin_evidence=args.origin_evidence,
                                  complete_basis=args.complete_basis, project_version=args.project_version,
                                  require_origin=args.require_origin)
    if args.cmd == "retire-rule":
        return store.retire_rule(args.key, args.reason, ws, expected_revision=args.rev)
    if args.cmd == "impact":
        return store.impact(args.source, ws, conditions=args.conditions, reason=args.reason,
                            sha256=args.sha256, version=args.version, previous_sha256=args.previous_sha256,
                            previous_version=args.previous_version, confirm=args.confirm)
    if args.cmd == "scan":
        return store.scan(ws, confirm=args.confirm)
    raise ValueError("неизвестная команда проекта")
