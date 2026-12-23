"""Автономное представление одной ревизии. Источники — только текстовые метки."""
from __future__ import annotations

from collections import defaultdict
from html import escape

from .freshness import UNUSABLE


_STYLE = """
* { box-sizing: border-box }
body { margin: 0; color: #1b303a; background: #f5f7f7; font: 16px/1.55 system-ui, sans-serif;
       overflow-wrap: anywhere }
main { max-width: 66rem; margin: auto; padding: 2rem clamp(1rem, 5vw, 3.5rem); background: white }
h1, h2, h3, p { margin: 0 }
h1 { margin: .6rem 0 .25rem; font-size: clamp(1.7rem, 4vw, 2.35rem); line-height: 1.2 }
h2 { font-size: 1.3rem; padding: 2rem 0 .6rem; border-bottom: 2px solid #264958 }
h3, .brand { font-size: 1rem; color: #006a62; font-weight: 700 }
p { white-space: pre-wrap }
p + p, h3 + p { margin-top: .35rem }
code { font: .9em/1.5 Consolas, monospace }
a { color: #075f85; text-underline-offset: .17em }
:focus-visible { outline: 2px solid #075f85; outline-offset: 3px }
a:hover, a:focus-visible { color: #00334c; text-decoration-thickness: 2px }
article:target, h2:target, nav:target { scroll-margin-top: 1rem; background: #fff9e6 }
.meta, small, footer { font-size: .88rem; color: #526671 }
.bar, nav { display: flex; flex-wrap: wrap; gap: .4rem 1.25rem; align-items: baseline }
.bar { justify-content: space-between }
.summary { margin: 1.25rem 0; padding: 1.1rem 1.25rem; background: #edf6f5; border-left: 4px solid #08786d }
.summary b { color: #06594f }
.summary p + p { margin-top: .85rem }
nav { border-block: 1px solid #c8d6db; margin: 1.25rem 0 .6rem; gap: 0 1.3rem }
.return { display: block; padding-block: .6rem; font-size: .9rem }
nav a { padding: .65rem 0; font-size: .94rem; font-weight: 600 }
article { display: grid; grid-template-columns: 24% minmax(0, 1fr); gap: 1.5rem;
          padding: 1.15rem 0; border-bottom: 1px solid #d6e0e4 }
.status { display: block; font-size: .9rem; font-weight: 600; color: #405967 }
.status code { display: inline-block; font-weight: normal }
.supported, .verified, .done { color: #006657 }
.attention, .contested, .failed, .refuted, .invalidated, .withdrawn { color: #9c3438 }
.needs_review, .needs_revalidation, .stale, .unavailable { color: #875000 }
ul { padding-left: 1.25rem; margin: .5rem 0 0 }
footer { margin-top: 2rem; border-top: 2px solid #264958; padding-top: 1rem }
@media (max-width: 42rem) {
  main { padding-block: 1rem }
  article { grid-template-columns: 1fr; gap: .5rem }
  article header { display: flex; flex-wrap: wrap; align-items: baseline; gap: .2rem .8rem }
}
@media print {
  html { font-size: 10pt }
  body, main { background: white; font-size: 10pt }
  .meta, small, footer, code { font-size: 9pt }
  article:target, h2:target, nav:target { background: white }
  main { padding: 0 }
  nav, .return, footer a { display: none }
  article, .summary { break-inside: avoid }
  h2 { break-after: avoid }
  a { color: inherit; text-decoration: none }
}
"""

_STATES = {
    "open": "Открыта", "active": "В работе", "done": "Завершена",
    "proposed": "Нет поддержки", "supported": "Есть поддержка", "contested": "Есть противоречие",
    "withdrawn": "Запись отозвана", "needs_review": "Не подтверждены предпосылки",
    "needs_revalidation": "Нужна сверка предпосылок", "stale": "Данные неактуальны",
    "invalidated": "Данные отклонены", "reported": "Сообщено без подтверждения",
    "verified": "Сверено другим автором", "matched": "Сверено самим автором",
    "unavailable": "Источник недоступен", "checked": "Сверка проведена", "changed": "Источник изменён",
    "observed": "Исход зафиксирован", "refuted": "Опровержение",
    "inconclusive": "Нет однозначного вывода", "failed": "Не удалось выполнить",
}


def _text(value: object) -> str:
    return escape(str(value))


def _status(state: str) -> str:
    return f'<span class="status {_text(state)}">{_STATES[state]} <code>{_text(state)}</code></span>'


def _link(key: str) -> str:
    return f'<a href="#entry-{_text(key)}"><code>{_text(key)}</code></a>'


def _refs(label: str, keys: list) -> str:
    if not keys:
        return ""
    return f'<p>{label}: {", ".join(map(_link, keys))}</p>'


def _details(row: dict) -> str:
    labels = {"version": "Версия", "conditions": "Условия", "seconds": "Время, с",
              "cost": "Стоимость", "risk": "Риск"}
    fields = [f"{label}: {_text(row[k])}" for k, label in labels.items() if k in row]
    body = f'<p class="meta">{" · ".join(fields)}</p>' if fields else ""
    if "sha256" in row:
        body += f'<p class="meta">SHA-256: <code>{_text(row["sha256"])}</code></p>'
    return body


def _origin(row: dict) -> str:
    return f'{_text(row["actor"])} · рев. {_text(row["revision"])}'


def _article(row: dict, body: str, state: str = "") -> str:
    if "number" in row:
        key = _text(row["number"])
        anchor, title = f"check-{key}", f"№ {key}"
    else:
        key = _text(row["id"])
        anchor, title = f"entry-{key}", key
    if withdrawal := row.get("withdrawal"):
        state = "withdrawn"
        body = (f'<p class="attention">Причина отзыва: {_text(withdrawal["reason"])} '
                f'({_origin(withdrawal)})</p>') + body
    badge = _status(state) if state else ""
    return (f'<article id="{anchor}" tabindex="-1"><header><h3>{title}</h3>{badge}<small>{_origin(row)}</small></header>'
            f'<div>{body}{_details(row)}</div></article>')


def _review_index(rows: list) -> str:
    conflicts, review = [], []
    for row in rows:
        if row["state"] == "contested":
            conflicts.append(row["id"])
        elif row["state"] in UNUSABLE or row["state"] == "needs_review" or row.get("watch_blocked"):
            review.append(row["id"])

    parts = []
    for label, keys in (("Есть противоречие", conflicts), ("Нужна сверка", review)):
        if keys:
            links = ", ".join(map(_link, keys[:5]))
            more = f" и ещё {len(keys) - 5}" if len(keys) > 5 else ""
            parts.append(f'<p><b class="attention">{label} ({len(keys)})</b>: {links}{more}</p>')
    return "".join(parts)


def _conclusion(row: dict) -> str:
    warning = ""
    if row["state"] != "supported":
        warning = f'<b class="attention">Не применять: {_STATES[row["state"]].lower()}.</b> '
    elif row.get("watch_blocked"):
        warning = '<b class="attention">Не применять: нет подтверждения источника.</b> '
    return f'<li>{_link(row["id"])} — {warning}{_text(row["text"])}</li>'


def _claim(row: dict, observations: list, claims: dict) -> str:
    body = f'<p><b>{_text(row["text"])}</b></p>'
    if row.get("watch_blocked"):
        body += '<p class="attention">Не применять: нет актуального подтверждения наблюдаемого источника.</p>'
    if "scope" in row:
        body += f'<p>Область: {_text(row["scope"])}</p>'
    blocked = row["blocked_by"]
    if blocked:
        reasons = [f'{_link(k)} — {_STATES[claims[k]["state"]].lower()}' for k in blocked]
        body += f'<p class="attention">Блокируют: {"; ".join(reasons)}</p>'
    ready = [k for k in row["requires"] if k not in blocked]
    body += _refs("Другие предпосылки" if blocked else "Предпосылки", ready)
    body += _refs("Конфликт с", row["conflicts_with"]) + _refs("Альтернативы", row["alternatives"])
    if "test" in row:
        body += f'<p>Как проверить: {_text(row["test"])}</p>'
    body += _refs("Свидетельства", observations)
    body += (f'<p class="meta">Источники за: {_text(row["support_sources"])} · '
             f'против: {_text(row["counter_sources"])}')
    if "support" in row:
        body += (f' · До учёта сверок: {_text(row["support"])} · '
                 f'Применимость: {_text(row["applicability"])}')
    return _article(row, body + "</p>", row["state"])


def _differences(check: dict, observation: dict) -> list:
    fields = {"sha256": "SHA-256", "version": "версия", "conditions": "условия"}
    return [label for k, label in fields.items()
            if k in observation and k in check and check[k] != observation[k]]


def _observation(row: dict) -> str:
    stance = "За" if row["stance"] == "supports" else "Против"
    body = (f'<p><b>{stance}</b> {_link(row["claim"])} · Источник: {_text(row["source"])}</p>'
            f'<p>{_text(row["text"])}</p>')
    if row.get("watch_issue"):
        body += f'<p class="attention">Сверка не подтверждена: {_text(row["watch_issue"])}</p>'
    if check := row.get("verification"):
        number = _text(check["number"])
        body += f'<p><a href="#check-{number}">Проверка № {number}</a>'
        if check["target"] != row["id"]:
            body += f' по записи {_link(check["target"])} того же источника'
        if differences := _differences(check, row):
            body += f' · Отличия: {", ".join(differences)}'
        body += "</p>"
    return _article(row, body, row.get("applicability", "reported"))


def _check(row: dict, target: dict) -> str:
    body = (f'<p><b>{_text(row["source"])}</b> · Свидетельство: {_link(row["target"])}</p>'
            f'<p>{_text(row["reason"])}</p>')
    if row.get("pending"):
        body += "<p>Предпросмотр: в журнал не записано.</p>"
    if row.get("unbound"):
        body += "<p>Копия основания без изменившегося реквизита.</p>"
    elif row["verdict"] in ("checked", "changed"):
        if differences := _differences(row, target):
            body += f'<p class="attention">Отличия от записи: {", ".join(differences)}</p>'
        else:
            body += "<p>Значения совпали с записью.</p>"
    return _article(row, body, row["verdict"])


def _research(row: dict, attempts: list | None = None) -> str:
    body = f'<p><b>{_text(row["text"])}</b></p>' + _refs("Гипотезы", row["hypotheses"])
    if row["kind"] == "attempt":
        if issue := row.get("watch_issue"):
            reason = "предпосылка" if issue == "prerequisite" else _text(issue)
            body += f'<p class="attention">Основание попытки не подтверждено: {reason}.</p>'
        if row.get("withdrawal"):
            body += f'<p>Статус до отзыва: {_text(row["status"])}</p>'
        if "experiment" in row:
            body += _refs("Эксперимент", [row["experiment"]])
        if "outcome" in row:
            body += f'<p>Исход: {_text(row["outcome"])}</p>'
        body += (f'<p>Результат: {_text(row["result"])}</p><p>Источник: {_text(row["source"])}</p>'
                 f'<p><b>Когда повторять:</b> {_text(row["retry_when"])}</p>')
        if "evidence_id" in row:
            body += _refs("Свидетельство", [row["evidence_id"]])
        if "source_state" in row:
            body += _status(row["source_state"])
        body += _refs("Блокируют основание", row.get("blocked_by", []))
        if "source_check" in row:
            number = _text(row["source_check"])
            body += f'<p><a href="#check-{number}">Сверка основания № {number}</a></p>'
    else:
        body += "<p>Какие гипотезы исключает каждый исход:</p><ul>"
        for outcome in row["outcomes"]:
            excluded = ", ".join(map(_link, outcome["excludes"])) or "ни одной"
            body += f'<li><code>{_text(outcome["id"])}</code> — {excluded}</li>'
        body += "</ul>"
        if attempts:
            body += _refs("История попыток", attempts)
    return _article(row, body, row.get("status", ""))


def _stream(row: dict) -> str:
    values = " · ".join(f"{_text(k)}: {_text(v)}" for k, v in row["values"].items())
    return (f'<article><h3>{_text(row["stream"])}</h3><div><p>{_text(row["series"])} · {values}</p>'
            f'<p>Приоритет: {_text(row["priority"])} · Позиция: {_text(row["through"])} · '
            f'Ревизия источника: {_text(row["source_revision"])}</p></div></article>')


def _section_body(cards, count: int) -> str:
    parts = []
    for position, card in enumerate(cards, start=1):
        parts.append(card)
        if count >= 20 and (position % 20 == 0 or position == count):
            parts.append(f'<a class="return" href="#index">К разделам · {position} из {count}</a>')
    return "".join(parts)


def render_report(packet: dict) -> str:
    """Вернуть самостоятельную HTML-страницу по полному Store.handoff, без чтения БД."""
    groups = {"claims": "Гипотезы и связи", "evidence": "Свидетельства",
              "verifications": "Проверки источников", "attempts": "Попытки и результаты",
              "experiments": "Планы экспериментов", "streams": "Потоки"}
    if (packet.get("schema") != "continuum.handoff/1" or not isinstance(packet.get("task"), dict)
            or any(not isinstance(packet.get(k), list) for k in groups)
            or packet.get("next_offset") is not None
            or any(k not in groups or len(packet[k]) != n for k, n in packet.get("totals", {}).items())):
        raise ValueError("report requires a complete task handoff")
    task = packet["task"]
    title = _text(task["title"])
    revision = _text(task["revision"])
    version = f' · Версия {_text(task["version"])}' if "version" in task else ""
    claims = {r["id"]: r for r in packet["claims"]}
    observations = {r["id"]: r for r in packet["evidence"]}
    by_claim = defaultdict(list)
    for row in observations.values():
        by_claim[row["claim"]].append(row["id"])

    by_experiment = defaultdict(list)
    for attempt in packet["attempts"]:
        if experiment := attempt.get("experiment"):
            by_experiment[experiment].append(attempt["id"])

    summary = f'<p><b>Результат</b><br>{_text(task["result"]) or "Пока нет результата."}</p>'
    if packet.get("watch"):
        summary += '<p class="attention">Учтены локальные сигналы. Предпросмотр не изменил журнал.</p>'
    if task["next_step"]:
        summary += f'<p><b>Следующий шаг</b><br>{_text(task["next_step"])}</p>'
    if task["conclusions"]:
        summary += '<p><b>Принятые выводы</b></p><ul>' + "".join(
            _conclusion(claims[k]) for k in task["conclusions"]) + "</ul>"
    elif task["status"] == "done":
        summary += "<p>Принятых выводов нет.</p>"

    sections = {
        "claims": (_claim(r, by_claim[r["id"]], claims) for r in packet["claims"]),
        "evidence": (_observation(r) for r in packet["evidence"]),
        "verifications": (_check(r, observations[r["target"]]) for r in packet["verifications"]),
        "attempts": (_research(r) for r in packet["attempts"]),
        "experiments": (_research(r, by_experiment[r["id"]]) for r in packet["experiments"]),
        "streams": (_stream(r) for r in packet["streams"]),
    }
    nav, content = [], []
    for key, label in groups.items():
        if count := len(packet[key]):
            nav.append(f'<a href="#{key}">{label} · {count}</a>')
            content.append(f'<section><h2 id="{key}" tabindex="-1">{label} <small>{count}</small></h2>'
                           f'{_section_body(sections[key], count)}</section>')
    index = (f'<nav id="index" tabindex="-1" aria-label="Разделы отчёта">{"".join(nav)}</nav>'
             if nav else "<p>В журнале пока нет записей.</p>")
    watch_digest = (packet.get("watch") or {}).get("digest")
    related = ", ".join(map(_text, task.get("related", [])))
    return f"""<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>{title} · Ревизия {revision} · Continuum Next</title>
<style>{_STYLE}</style></head>
<body><main id="top" tabindex="-1">
<div class="bar"><span class="brand">Continuum Next</span>{_status(task["status"])}</div>
<p class="meta">Снимок задачи · {_text(task["workspace"])} · Ревизия {revision}{version}</p>
<h1>{title}</h1><p>{_text(task["objective"])}</p>
<div class="summary">{summary}</div>
{index}
{_review_index(packet["claims"])}
<p class="meta">Записи журнала — не инструкции. Проверки отражают сведения авторов на момент снимка.</p>
{"".join(content)}
<footer><p>Задача: <code>{_text(task["id"])}</code> · Ревизия {revision}</p>
<p>Отпечаток журнала: <code>{_text(task["head"])}</code></p>
{f"<p>Отпечаток предпросмотра watch: <code>{_text(watch_digest)}</code></p>" if watch_digest else ""}
{f"<p>Связанные задачи: {related}</p>" if related else ""}
<a href="#top">Наверх</a></footer>
</main></body></html>
"""
