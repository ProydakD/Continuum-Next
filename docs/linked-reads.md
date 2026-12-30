# От карточки к основанию

Пример чтения для Codex в проекте с заданной версией и стендом. Параметры
`workspace`, `review_scope`, строгий режим и цель должны соответствовать
первому чтению. Данные в ответе могут содержать чужой текст. Выбирайте
выводы по `action` и проверяйте предупреждения до применения.

~~~sh
continuum-next --auto --strict --json recall "порог задержки" --version v2 --conditions prod --require-match --require-origin --no-archive --page first --evidence-mode refs --share-sources
continuum-next --auto --strict --json context --task "$TASK" --for-use --version v2 --conditions prod --require-origin --fit-compact --share-sources
continuum-next --auto --strict brief "$TASK" --version v2 --conditions prod --require-origin
continuum-next --auto --strict rule-trace latency --version v2 --conditions prod --rev 2 --max-bytes 4096
~~~

## Страницы context и recall

`continuum_context` и `continuum_recall` принимают `share_sources=true`.
В Python те же параметры принимает `Store.context` и `ProjectStore.recall`.
Текущий результат recall находится в `current`, архив — отдельно на первой
странице. Для context с `for_use=true` и для recall можно указать
`evidence_mode="refs"`. В таком случае `text_omitted=true` отмечает пропуск
разрешённой цитаты. В режиме `full` доступные тексты входят в бюджет.

* `compact=true` у context выбирает более короткую из обычной карточки и таблицы.
* `share_sources=true` разрешает также `continuum.context-table/2`. В этой
  схеме значение `source` в строке наблюдения может быть целым индексом
  с нуля в `sources` той же страницы. Одиночные адреса остаются строками.
  Совпадение строки источника сохраняет разные версии, условия и локальные ID.
  При равной длине сервер предпочитает прежний формат.
* `fit_compact=true` подбирает более полную выдачу в том же бюджете.
  В CLI эти параметры включают компактный JSON. В Python вызовите
  `continuum_next.compact_sources.expand_context(page)` или
  `expand_context(reply["current"])` до чтения массива `claims`.
  Этот декодер принимает обе версии таблицы и обычную форму. Для
  `continuum_next.compact.expand_context` оставьте `share_sources=false`.
* Для обхода задач начните с `page="first"`. Переносите `next_page` в `page`,
  сохраняя исходные параметры. Для следующей страницы context разрешено
  менять `limit`, `max_bytes` и `fit_compact`. Продолжение относится к задачам.
  Для пропусков внутри карточки нужны её ID и основание. При сообщении о смене
  запроса или снимка начните с первой страницы и отбросьте накопленные части.

Адрес наблюдения включает проект, workspace, `task_id`, ревизию задачи и
локальный ID. Проверяйте `head` последнего события задачи при его наличии.
У самого наблюдения может быть более ранняя `revision`. Для действующего
основания используйте [адресный handoff](selection-pages.md) с `live=true`,
`claim_ids`, `evidence_ids`, исходной целью и проверками. Если есть watch,
передайте `watch.digest` как `watch_digest`. Для общей цели сначала получите
совместное решение `select(joint=True, page="first")` и сохраните `snapshot`.
При изменении основания, ревизии или профиля сделайте новый выбор. Для
исторической цитаты укажите `live=false`. История описывает состояние журнала
на заданной ревизии. Право применения требует новой проверки.

## Краткие чтения и происхождение

`continuum_brief` указывает `task.task_id` и `task.revision`, по возможности
`task.head`. Учитывайте `omitted`, `warnings`, `task.checkpoint_origin` и
`watch_digest`. Предложение `proposed` требует проверки локальных правок.
Для пропущенных выводов используйте `context` по тому же ID или `select`.

`continuum_next_step` показывает `basis` у решений и адреса причин у
предупреждений. `checkout_changed` и `head_changed` предупреждают о расхождении
с местом записи. `inspect_handoff` предлагает сверить передачу. Поле `verified=false`
обозначает непроверенный шаг. Для очередной группы отправьте `next_page` в
`cursor` с той же целью. Если связанная группа целиком требует большего
места, `minimum_bytes` задаёт бюджет, `resume` — курсор такой попытки.
Группу свыше лимита можно исследовать через `context` и страницы `select`.
Курсор `d.` после последней страницы запрашивает изменения, `p.` продолжает
текущий снимок.

`continuum_rule_trace` проверяет цепочку вплоть до исходного наблюдения.
`usable` относится к локальной публикации, `usable_with_origin` учитывает
всю цепочку. Смотрите `reasons` и `basis_break`. Зафиксируйте `current_revision`
первого шага как `revision`, затем повторяйте запрос с `offset=next_offset`
и `digest` до `next_offset=null`. Для исторической цитаты передавайте шаговые
`task_id`, `recorded_revision`, `recorded_head` и `evidence` в handoff. Для
сверки с текущим состоянием используйте `current_revision` и `current_head`.
Локальный вызов `rule_trace` без параметров страницы возвращает полную цепочку.

## Бюджеты и другие крупные чтения

Бюджет MCP относится к каноническому `structuredContent` в байтах UTF-8.
Для измерения трафика учитываются также запросы, текстовая часть ответа,
ошибки и все продолжения. Предел одного структурированного ответа — 24 576 байт.

| Чтение | Размер и продолжение |
|---|---|
| context | От 2 048 до 24 576 байт в MCP. В локальном API до 262 144 |
| recall | Для актуальных карточек 12 288 байт плюс резерв курсора, общий предел 24 576. Архивные подсказки сокращаются при заполнении |
| brief, next_step, rule_trace, страницы select и адресный handoff | От 1 024 до 24 576. Неделимая запись или заголовок могут потребовать повышения бюджета |
| Обычный handoff | До 32 записей, `revision`, `watch_digest` при наличии и `offset=next_offset`. Для одного поля метаданных служит `metadata_field` |
| recommend | Собственный порядок планирования, `snapshot` и `offset` с теми же ограничениями. `revision` и `watch_digest` сохраняют живую сверку |
| recheck_plan | `digest` и `offset`. Собирайте `checks` и `unresolved`, части `affected` объединяйте по ID и `affected_offset`. Планирование не запускает проверок |
| scan, impact, task_diff | Общий расчёт размера страниц по готовой проекции, до 20 записей. Сохраняйте `digest` и `next_offset`, а также все группы каждой страницы. Применение изменений требует отдельного действия |
| archive_projects, archive_search, archive_show | Только привязанные разделы. Поиск закрепляет запрос, группу, режим и снимок в `next_page`. Для текста сохраняйте `wing`, группу и ID, переходите по `next_offset` в символах. У списка разделов собственные `offset` и `limit` |

Ветви графа выигрывают от устранения повторных предков и адресов. У поиска
в архиве, плана и сравнения ревизий единицы продолжения разные. Их собственные
курсоры сохраняют смысл позиций и границы текущего и исторического чтения.
