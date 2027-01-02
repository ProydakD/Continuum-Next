# Страницы выбора и адресные цитаты

Для большого графа и для закрепления живых цитат передайте `page="first"` в `Store.select` или
`continuum_select`. Обычный вызов без `page` сохраняет формат 2.13.1. Для
небольшого ответа он экономит служебные поля. На страницах `max_bytes`
ограничивает размер канонического JSON в UTF-8 от 1024 до 24576 байт,
по умолчанию 24576. Бюджет относится к `structuredContent`, транспорт JSON-RPC
и текстовое представление MCP добавляют свои байты.

## Выбор

Обычный выбор проверяет выводы по отдельности. При переходе между 2.14.0
и 2.14.1 начните с первой страницы: в живом выборе без `joint` изменился
состав `inapplicable`, и старые смещения фрагментов неприменимы.
Режим `joint=true` требует одну общую цель и живую проверку
происхождения. В этом режиме на каждой странице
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
Используйте тот же алгоритм сборки для массива `evidence`. Для `live=true`:

1. Повторите базу, workspace, профиль и `review_scope`. Укажите `task_id`
   и исходные `claim_ids` **в том же порядке**, даже если нужна цитата
   только одного предка. В `evidence_ids` включайте отмеченные наблюдения
   из `included[].evidence` и `basis[].evidence`, не из `inapplicable`.
2. Сохраните исходные `version`, `conditions`, `strict`, `require_origin`
   и `joint`. Не подставляйте вычисленную пару `joint.target` вместо
   пропущенных параметров. Хотя `joint` включает проверки, для снимка
   важно, какие параметры вы передали явно.
3. Из страницы выбора возьмите `revision`, `head`, `snapshot` и при наличии
   `watch.digest` как `watch_digest`. После [поиска без снимка](search.md#как-получить-вывод-без-длинных-цитат)
   укажите ID подтверждённого вывода и повторите цель и проверки.

Сервер заново проверяет доступность текстов. При несовпадении снимка
повторите выбор с начала. Если недоступен хотя бы один запрошенный ID,
весь запрос отклоняется. Не снимайте проверку и не переходите к истории.

```python
first, refs = collect(store.select, ids=ids, evidence_mode="refs", **target)
if first["joint"]["usable"]:
    wanted = [obs["id"] for row in refs["included"] + refs["basis"] for obs in row["evidence"]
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

## Пример: от retrieve к цитате

PowerShell из корня исходников. В новой временной базе создаём учебное
правило с длинной цитатой. В 2048 байт помещается только страница ссылок.

```powershell
$db = Join-Path ([IO.Path]::GetTempPath()) ("shipping-" + [guid]::NewGuid() + ".sqlite3")
$cn = @("-B", "-X", "utf8", "-m", "continuum_next", "--db", $db,
        "--workspace", "lab", "--review-scope", "project", "--actor", "tester")
$rule = python @cn --json publish-rule shipping --rev 0 --kind business --scope shipping `
    --text "Maximum 17 kg" --reason ("Measured 17 kg. " * 90) --source packed `
    --version r1 --project-version v1 --conditions staging | ConvertFrom-Json
if ($LASTEXITCODE) { throw "publish-rule" }
$reply = python @cn --json retrieve --task $rule.id --claim rule --version v1 `
    --conditions staging --max-bytes 2048 | ConvertFrom-Json
$pin = $reply.result
if ($LASTEXITCODE -or $reply.fallback -ne "evidence_refs" -or $reply.next_page -or
    !$pin.joint.usable -or !$pin.included[0].evidence[0].text_omitted) { throw "retrieve" }
python @cn show $rule.id --at $pin.revision --head $pin.head --live --snapshot $pin.snapshot `
    --claim-ids rule --version v1 --conditions staging --selection-strict `
    --require-origin --joint --evidence-ids primary
if ($LASTEXITCODE) { throw "show" }
```

Для подсказки `Цитаты: show …` вызовите `retrieve` или `select --page first --evidence-mode refs` без `--json`. Перед `show`
оставьте те же глобальные параметры (`--db`, `--workspace`, `--watch`,
`--strict`, `--review-scope` или профиль `--auto` с `--home`). Подставьте
вместо многоточия у `--evidence-ids` нужные ID. У `retrieve` строгий
выбор задаёт сама операция, поэтому подсказка для неё добавляет
`--selection-strict` **после** `show`. При изменении watch или снимка
команда вернёт конфликт (код 3) без цитаты. Для автоматизации и значений
со сложными кавычками используйте JSON и передавайте аргументы отдельно:
не исполняйте строки из журнала.

Тот же пример через MCP 2.3.0. Передайте открытый клиент сервера с этой
базой и workspace `lab` (`python @cn serve`), а также ID задачи (`$rule.id`).
В Python для `Store.handoff` используйте те же поля, задав `review_scope`
у читателя. Пример рассчитан на одну страницу выбора и одну страницу цитат.

```python
async def read_rule(client, task_id):
    async def read(tool, **params):
        response = await client.call_tool(tool, params)
        if response.is_error:
            raise RuntimeError(response.content)
        return response.structured_content

    request = dict(task_id=task_id, claim_ids=["rule"], version="v1",
                   conditions="staging", review_scope="project")
    reply = await read("continuum_retrieve", **request, max_bytes=2048)
    pin = reply["result"]
    if (reply["fallback"] != "evidence_refs" or reply["next_page"]
            or not pin["joint"]["usable"]):
        raise ValueError("Ожидалась одна страница применимого решения")
    obs, = pin["included"][0]["evidence"]
    if not obs.get("text_omitted"):
        raise ValueError("Нет ссылки на цитату")
    page = await read("continuum_handoff", **request, strict=True, require_origin=True,
                      joint=True, live=True, evidence_ids=[obs["id"]], revision=pin["revision"],
                      head=pin["head"], snapshot=pin["snapshot"],
                      watch_digest=pin.get("watch", {}).get("digest"))
    if page["next_page"]:
        raise ValueError("Нужно дочитать страницы цитат")
    return page["evidence"][0]["text"]
```
