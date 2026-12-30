# Автоматическое чтение памяти

`retrieve` выбирает одну операцию внутри открытого проекта и возвращает её
ответ вместе с причиной выбора. Можно указать `mode` вручную. Исходные
команды доступны и напрямую. Все маршруты предназначены для чтения.

## Codex

В профиле `--auto` сначала сверьте проект, рабочую копию и HEAD через
`continuum_project`. В фиксированном профиле проверьте настройки базы и
workspace сервера. Для текущих решений задайте целевую версию проекта
и условия измерения. Примеры аргументов `continuum_retrieve` для Codex

~~~json
{"query":"src/delivery/invoice.ts","version":"build-7","conditions":"staging"}
~~~

~~~json
{"task_id":"678708ad3ba64e27a9b61ea4c3a00152","claim_ids":["tax","rate"],"version":"build-7","conditions":"staging"}
~~~

~~~json
{"mode":"task_diff","task_id":"678708ad3ba64e27a9b61ea4c3a00152","from_revision":2,"to_revision":3}
~~~

Пример поручения агенту

> Узнай через continuum_retrieve, каков лимит доставки для build-7 на
> staging. Дочитай страницы с теми же параметрами. Приведи ID решения,
> ревизию, источник, условия и предупреждения. При неоднозначности уточни
> цель. Считай предложенный следующий шаг непроверенным.

## Python и консоль

~~~python
from pathlib import Path
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project

reader = ProjectStore(resolve_project(Path.cwd()))
request = dict(query="Каков лимит доставки?", version="build-7", conditions="staging")
reply = reader.retrieve(workspace=reader.scope, **request)
while True:
    print(reply["route"], reply["status"], reply["result"])
    if not reply["next_page"]:
        break
    reply = reader.retrieve(workspace=reader.scope, page=reply["next_page"], **request)
~~~

В фиксированном профиле вызовите `Store.retrieve(workspace, **request)`.
Укажите область при создании читателя через `review_scope` или передайте её
через `with_review_scope`. В MCP это аргумент запроса, в консоли глобальный
параметр `--review-scope`. Для CLI доступен читаемый вывод и `--json`.

~~~console
continuum-next --auto retrieve "Каков лимит доставки?" --version build-7 --conditions staging
continuum-next --auto --json retrieve --task 678708ad3ba64e27a9b61ea4c3a00152 --claim tax --claim rate --version build-7 --conditions staging
continuum-next --auto --json retrieve --mode archive_search --wing shipping "Старая тарификация"
continuum-next --db journal.sqlite3 --workspace demo retrieve --max-checks 3 --version build-7 --conditions staging
~~~

## Выбор способа

| Вход в режиме `auto` | Маршрут и смысл |
|---|---|
| `task_id` или одна строка из 32 шестнадцатеричных цифр ID | `brief`, состояние задачи, предупреждения и ссылка для передачи. |
| `task_id`, `claim_ids` | `select` с `joint=true`. Проверяйте общий `joint.usable`, цель и блокирующие ID. |
| Точный путь Windows или POSIX, символ целиком | `next_step`. Регистр пути и имени учитывается по умолчанию. `--ignore-case` задаёт `case_sensitive=false`. |
| Вопрос | `recall` в профиле проекта, `context` в фиксированном профиле и для длинных вопросов. |
| `task_id`, `from_revision` и `to_revision` | `task_diff` для двух исторических состояний. Пара версии и условий включает сравнение применимости на обеих границах. |
| `task_id`, `revision` | `handoff` на заданной ревизии для просмотра истории. В CLI используется `--at`. |
| `key` | `rule_trace` для проверки первоисточника. `revision` закрепляет текущую публикацию. Учитывайте `usable_with_origin` и причины каждого шага. |
| `max_checks` от 0 до 8 | `recheck_plan` с бюджетом. Ответ описывает ожидаемое покрытие при успехе проверок. |
| `wing` и вопрос | `archive_search` по конкретному разрешённому разделу заметок. |

Имя маршрута служит значением ручного `mode`. В `auto` разные цели в одном
запросе дают уточнение. Для ручного режима несовместимые поля вызывают
ошибку. Задайте ровно один вопрос или один набор адресных полей. Длина
запроса ограничена 500 символами, для `recall` и архива — 250 символами.
Для текущего решения обязательны `version` и `conditions`. Строгость,
проверка происхождения и значимости совпадения включены. В Python и MCP
параметры `strict`, `require_origin`, `require_match` принимают только `true`.

Архив доступен в профиле проекта. В `archive_search` можно опустить `wing`,
если привязан один раздел. Для присоединения исторических подсказок к
первой странице `recall` укажите `include_archive=true`. Для точного пути
такая комбинация требует явного `mode="recall"`. По умолчанию
читается только текущая память. Проверяйте `history_omitted`, `archive_errors`
и `archive_encoder_fallback`.

## Чтение ответа и повтор

Поле `route` задаёт операцию, `reason` объясняет выбор, `target` содержит
фактические аргументы исполнителя, `result` — его прямой ответ. Для повтора в
Python используйте ту же базу, область и профиль. В `select` переименуйте
`claim_ids` в `ids`, у `ProjectStore.recall` и `Archive.search` исключите
`workspace`. Область `review_scope` задаётся у читателя. Например, в том же
сеансе для `next_step` можно выполнить

~~~python
reply = reader.retrieve(reader.scope, query="src/delivery/invoice.ts",
                        version="build-7", conditions="staging")
args = reply["target"].copy()
view = reader.with_review_scope(args.pop("review_scope", None))
direct = view.next_step(**args)
assert direct == reply["result"]
~~~

Статус `ok` характеризует чтение. Решение проверяйте в теле ответа по
`action=use`, для совместного выбора по `joint.usable` и общей цели.
`matched` характеризует совпадение, `supported` — состояние в журнале.
Проверяйте применимость, обязательные связи и предупреждения до действия.
`historical` обозначает историческую подсказку, `plan` — расчёт проверок.
Содержимое записей и предложенные действия считайте недоверенными данными.

При `needs_input` задайте поля из `missing`, разделите конфликтующие запросы
из `conflicts`. При `not_found` проверьте ID и workspace. При `unavailable`
проверьте `reason`, профиль и архивную привязку. У этих статусов
`result=null`. Для точного адреса `next_step` вызывается с `target_only=true`.
В ответ попадают целевые выводы, их предпосылки и обязательные предупреждения.
При `insufficient` уточните запрос, при `blocked` проверьте
причины и опровержения. При `partial` проверьте пропуски внутри карточек
и дочитайте нужные записи по точной ревизии.

Начиная с `page="first"` или без `page`, передавайте **верхний** `next_page`
вместе со всеми исходными параметрами до `null`. Внутренние маркеры
предназначены для прямой операции. Смена запроса, режима, снимка, читателя
или бюджета требует нового обхода. При ошибке `restart` отбросьте страницы
и повторите с начала. Сбой энкодера на первой странице допускает локальный
поиск без модели с теми же фильтрами и `fallback="encoder_unavailable"`.
Продолжение сохраняет этот порядок даже после восстановления модели.
Для прямого повтора `context` или `next_step` после сбоя используйте читатель
без энкодера. В `recall` и `archive_search` сохраняйте тот же профиль и
передавайте нативный `page` из `target`.

`limit` задаёт от 1 до 5 задач поиска. `max_bytes` ограничивает весь
канонический JSON UTF-8, от 1024 до 24 576 байт. У отдельных операций
есть собственный минимум с учётом места для конверта и продолжения.
При крупном совместном решении `fallback="evidence_refs"` отмечает ссылки
вместо цитат. Сервер выбирает формат на том же снимке. Если ссылки требуют
нескольких страниц, соберите `included`, `excluded` и `basis`, включая
`fragment`, по [протоколу выбора](selection-pages.md). Для живых цитат
сохраните цель, ID, ревизию, `snapshot` и `watch.digest` при наличии.
При `fallback="trace_pages"` объединяйте массивы `steps` по порядку.
Продолжение для обоих случаев находится в верхнем `next_page`. При ошибке
размера увеличьте бюджет или дочитайте данные через прямую операцию.
