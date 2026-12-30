# Страницы выбора и адресные цитаты

В 2.14.0 для большого графа передайте `page="first"` в `Store.select` или
`continuum_select`. Обычный вызов без `page` сохраняет формат 2.13.1. Для
небольшого ответа он экономит служебные поля. На страницах `max_bytes`
ограничивает размер канонического JSON в UTF-8 от 1024 до 24576 байт,
по умолчанию 24576. Бюджет относится к `structuredContent`, транспорт JSON-RPC
и текстовое представление MCP добавляют свои байты.

## Выбор

Обычный выбор проверяет выводы по отдельности. `joint=true` требует одну
общую цель и живую проверку происхождения. На каждой странице
`continuum.selection-page/1` читайте `joint.usable`, `joint.target`
или `joint.reason` и `joint.blocking_ids`. При отказе причины отдельных
выводов приходят в `excluded`. `basis` содержит обязательных предков по
одному разу. Рёбра задаёт `requires` каждого узла. Живая страница скрывает
тексты недоступных решений и неактивных наблюдений.

Во всех вызовах сохраняйте исходные параметры, включая порядок ID, цель,
`review_scope`, `strict`, `require_origin`, `joint`, `evidence_mode` и бюджет.
Передавайте `next_page` как следующий `page` до значения `null`.
`complete=true` означает, что весь ответ с доступными цитатами помещается
на одной странице. На последней странице многостраничной выдачи
`complete` остаётся ложным. При смене задачи, основания, проекции читателя,
профиля или наблюдения watch повторите выбор с `page="first"` и отбросьте
полученные части. Если заголовок и минимальный фрагмент превышают бюджет,
ошибка `minimum N UTF-8 bytes` сообщает размер для продвижения с этого места.
При увеличении бюджета начните заново.

Крупный элемент массива занимает отдельные страницы. Склейте
`fragment.json` до `fragment.end=true` и декодируйте одну запись.
`fragment.offset` измеряется в символах Python от начала её канонического
JSON, верхний `offset` считает целые записи. Пример для открытого `store`
и `task_id` с выводами `latency` и `capacity`:

```python
import json


def collect(read, **params):
    cursor, partial = "first", ""
    seen = set()
    while cursor is not None:
        if cursor in seen:
            raise ValueError("Повтор курсора")
        seen.add(cursor)
        page = read(page=cursor, **params)
        if cursor == "first":
            first = page
            groups = ("evidence",) if "evidence" in page else ("included", "excluded", "basis")
            rows = {group: [] for group in groups}
        if page["snapshot"] != first["snapshot"]:
            raise ValueError("Снимок изменился")
        if part := page.get("fragment"):
            if len(partial) != part["offset"]:
                raise ValueError("Пропуск в записи")
            partial += part["json"]
            if part["end"]:
                rows[part["group"]].append(json.loads(partial))
                partial = ""
        else:
            for group in groups:
                rows[group].extend(page[group])
        cursor = page["next_page"]
    if partial:
        raise ValueError("Незаконченная запись")
    return first, rows


ids = ["latency", "capacity"]
target = dict(task_id=task_id, joint=True, conditions="prod", version="v2")
decision, graph = collect(store.select, ids=ids, **target)
if decision["joint"]["usable"]:
    print(decision["joint"]["target"], graph["basis"])
else:
    print(decision["joint"]["blocking_ids"], graph["excluded"])
```

Для MCP передайте `claim_ids` вместо `ids` и читайте `structuredContent`.
В CLI глобальные `--strict` и `--review-scope` ставятся перед командой.

```sh
continuum-next --json select "$TASK" latency capacity --joint --conditions prod --version v2 --page first --max-bytes 4096
continuum-next --json select "$TASK" latency capacity --joint --conditions prod --version v2 --page "$NEXT_PAGE" --max-bytes 4096
```

## Нужны только отдельные цитаты

Запросите `evidence_mode="refs"` при выборе. У доступных наблюдений вместо
`text` появится `text_omitted=true`. Адрес включает пространство, `task_id`,
`revision`, `head` ревизии задачи и локальный ID наблюдения. Поле `revision`
самого наблюдения может указывать более раннее событие. Для живой ссылки
сохраните ещё `snapshot` выбора, исходный запрос и `watch.digest`, если он есть.

`Store.handoff` и `continuum_handoff` принимают от 1 до 16 уникальных
`evidence_ids` на одну задачу и выдают страницы `continuum.evidence-page/1`.
Используйте тот же алгоритм сборки для массива `evidence`. При `live=true`
обязательны ревизия, исходные `claim_ids` и сверка watch при наличии.
Сервер заново проверяет доступность текстов на текущем снимке. Передайте
`head` и `snapshot` для контроля привязки. Для ссылок из контекста без
`snapshot` повторите цель и режим проверки, укажите ID подтверждённого
вывода. Если любой запрошенный текст недоступен, весь запрос завершается
ошибкой. Для восстановления всего графа с цитатами обычно достаточно
`evidence_mode="full"` и продолжений выбора.

```python
first, refs = collect(store.select, ids=ids, evidence_mode="refs", **target)
if first["joint"]["usable"]:
    wanted = [obs["id"] for row in refs["included"] for obs in row["evidence"]
              if obs.get("text_omitted")]
    if wanted:
        _, quotes = collect(store.handoff, **target, claim_ids=ids, live=True,
                            evidence_ids=wanted[:16], revision=first["revision"],
                            head=first["head"], snapshot=first["snapshot"],
                            watch_digest=first.get("watch", {}).get("digest"))
        print(quotes["evidence"])
```

Для отдельного исторического чтения укажите `live=false`, ревизию, её
`head` и `evidence_ids`. Историческая цитата подтверждает содержание
записи на той ревизии. Текущую применимость проверяйте новым живым выбором.
В `select` ревизия без `watch_digest` запрашивает историю. Для адресных
цитат `handoff` требуется явный выбор между живым и историческим чтением.

```sh
continuum-next --json show "$TASK" --at "$REV" --head "$HEAD_DIGEST" --live --claim-ids latency capacity --joint --conditions prod --version v2 --snapshot "$SNAPSHOT" --evidence-ids sample
continuum-next --json show "$TASK" --at "$REV" --head "$HEAD_DIGEST" --history --evidence-ids sample
```

При активном watch дополните живой запрос `--watch-digest "$WATCH_DIGEST"`.
Старый `continuum_handoff` с `offset` и `limit` остаётся отдельным способом
получения журнала. Бюджет страницы цитат и `page` относятся к режиму
`evidence_ids`.
