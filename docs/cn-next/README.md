# Передача задачи по проверяемому основанию

В [2.7.0](../../CHANGELOG.md) эти режимы включаются отдельно. Сравнение и независимая приёмка **2.6.0**
проводились до смены номера версии, на зафиксированных снимках. Результаты:
[решение по направлениям](../../artifacts/cn-next-01/decision.md) ·
[независимая приёмка](../../artifacts/cn-next-01/acceptance.md) ·
[возобновление](../../artifacts/cn-next-01/RESUME.md).

Для **2.7.0**: [опыт методов и прямой замер](../planning-experience.md) ·
[программные испытания](trials.md) · [пересчёт](trial-metrics.md) ·
[локальные снимки](local-pilot.md) · [сессии исполнителей](sessions.md).
Это разные эксперименты: результаты не складываются между собой или с 2.6.0.

## Проверить на отдельном профиле

Python 3.11+ из корня репозитория. Ядро работает без сети и моделей. Для разбора
JS/TS нужны три пакета из extra `ast`; MCP подключается независимо. После установки
обе демонстрации работают без API, используют временные файлы и удаляют их сами.

```powershell
$lab = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ("cn-" + [guid]::NewGuid().ToString("N")))).FullName
python -m venv "$lab/env"
$py = "$lab/env/Scripts/python.exe"
& $py -m pip install ".[ast,mcp]"
& $py -B -X utf8 -m experiments.cn_panel
& $py -B -X utf8 -m experiments.cn_delivery --out "$lab/delivery.json"
```

Первая команда опыта создаёт контракт и JS, извлекает путь к полю из кода, принимает
предложение и передаёт БД новому процессу. Сверьте три результата: неизменный контракт
— `use / accepted`; тип строка и оборванный JSON — `recheck / blocked_basis`. Вторая
оставляет хронологию зарегистрированной смены и возврата источника; возврат байтов
не заменяет новый замер. Драйверы находятся в репозитории, не в wheel.

### Самостоятельная передача

Следующий пример создаёт отдельную **учебную** копию, не рабочую БД.

```powershell
$client = (New-Item -ItemType Directory -Path "$lab/client").FullName
& $py -B -c "from experiments.cn_panel import sample,dump; from pathlib import Path; import sys; root=Path(sys.argv[1]); dump(root/'targets.json',sample(root))" $client
$cn = @("-B", "-X", "utf8", "-m", "continuum_next", "--json", "--db", "$lab/demo.db")
$inspect = @("contracts", $client, "--targets", "$client/targets.json", "--version", "v1", "--conditions", "local")
$plan = & $py @cn @inspect | ConvertFrom-Json
$plan.groups.count.analysis | ConvertTo-Json -Depth 12
$plan.signals | Select-Object source,state,reason,observed
```

Просмотр не открывает журнал. Сверьте операцию, экспорт, номер аргумента, найденное
свойство `units`, все модули, среду, источники и гарантию **обязательного неотрицательного
целого**. Это фиксированный вопрос команды `contracts`, не универсальный анализ кода.
Ошибка входа — исправьте `targets.json` или исходник и повторите просмотр. Неполная
группа не принимается. Не редактируйте готовый ответ и не подменяйте его digest.

```powershell
if (-not $plan.ready) { throw "Нужна новая проверка входа" }
$accepted = & $py @cn --actor operator @inspect --confirm $plan.digest | ConvertFrom-Json
$live = $cn + @("--watch", "$client/continuum.contracts.json", "--actor", "reader")
$target = @("--version", "v1", "--conditions", "local")
$step = & $py @live next-step src/count.mjs @target | ConvertFrom-Json
$step | ConvertTo-Json -Depth 12
```

Читателю не передавали ключ задачи. На первой странице проверьте `match_status`,
`warnings`, `truncated`, `next_page`, адреса и тексты оснований. Сверьте сам код, а не
только статус. В этой демонстрации закрывать можно только неизменный вариант:

```powershell
if ($step.match_status -ne "matched" -or $step.truncated -or $step.warnings.Count -or
    -not ($step.decisions | Where-Object { $_.claim -eq "client" -and $_.action -eq "use" })) { throw "Не сдавать" }
$key = $step.task.task_id
$lease = & $py @live claim $key --rev $step.task.revision | ConvertFrom-Json
if ($LASTEXITCODE) { throw "Перечитайте ревизию и аренду" }
& $py @live finish $key --rev $lease.revision --result "Проверена проекция" --conclusion client @target
& $py @live context --task $key --for-use @target
& $py @live audit
```

Для отрицательной пробы замените тип поля до чтения или сдачи. Сначала `scan`,
затем при согласии `scan --confirm DIGEST` с **просмотренным** digest. Устаревший
план отклоняется. Ручной `impact` не заменяет проверку по закреплённому watch.
После зарегистрированной смены и возврата требуется новое `evidence` с другим
идентификатором, а не повторная сверка старой записи с прежним хешем.
После смены JS недостаточно прислать его новый SHA: требуется
повторный разбор. Для другого состава источников используйте отдельную копию и
профиль. Существующая конфигурация не перезаписывается. [Порядок отката, резервирование,
восстановление и удаление тестового профиля](operations.md). Не смешивайте версии писателей.

## Политика сдачи E3

| Смысл | Python: методы Store | CLI | MCP по stdio |
|---|---|---|---|
| Зарегистрировать обязательные ID при создании | `create_task(..., required_conclusions=["count"])` | `new ... --require-conclusion count` | `continuum_create_task`, поле `required_conclusions` |
| Найти без ID, проверить действие | `next_step(query=..., version=..., conditions=...)` | `next-step QUERY --version V --conditions C` | `continuum_next_step` |
| Проверить точную группу | `select(id, ["count"], version=..., conditions=...)` | `select ID count --version V --conditions C` | `continuum_select`, поле `claim_ids` |
| Закрыть с выводом на своей аренде | `finish_task(..., conclusions=["count"], expected_revision=..., version=..., conditions=...)` | `finish ID --rev N --result TEXT --conclusion count --version V --conditions C` | `continuum_finish_task` |
| Явно разрешить и затем отдельно запросить сдачу без подтверждения | `allow_unverified=True` при создании, затем `unverified=True, conclusions=[]` | `--allow-unverified`, затем `--unverified` | те же булевы поля |

* Запуск MCP на выбранном учебном профиле: `& $py @live serve`. Манифест задаёт оператор.
  Сервер не принимает произвольные пути от клиента. Регистрация исходников — локальные
  `contracts` и `continuum_next.contracts.preview/accept`, не удалённая команда.
* Обычный журнал по-прежнему допускает `conclusions=[]`, включая `strict`. С политикой
  требуются все 1–16 заявленных ID, совместимая пара версии проекта и условий,
  проверяемое наблюдение для каждого вывода и всех обязательных предпосылок. Достаточно
  одного из независимых поддерживающих наблюдений. Свободный текст не создаёт вывод.
  Для ручного журнала обязательный ID — критерий оператора, не доказательство смысла
  произвольной фразы. Без watch проверяется зарегистрированная идентичность, а не файловая система.
  Автогруппа дополнительно фиксирует источники и хеши прочитанных модулей; полнота
  `complete_basis` **не** приписывается.
* На защищённой задаче различайте исторический `status=done`, `completion=verified` либо
  `unverified` и **сегодняшнюю** применимость. Для применения — `context --for-use`,
  `brief`, живой `select`, `next-step`, а в проектной памяти — `recall`. Проверяйте целевую
  версию и условия: когда условия не указаны, защищённая задача требует повторной проверки.
  Выводы из защищённой задачи при публикации копируются с проверкой
  исходной цепочки; для иных публикаций есть `--require-origin`. `show --at N`, история,
  обычный контекст и старые ревизии для расследований, а не разрешение на действие.
* Записи группы, проекция, индекс и отказ контролируются транзакцией SQLite. Проверка
  манифеста и повторный замер перед фиксацией сокращают окно гонки, но не блокируют
  файлы. Манифест создаётся **до** транзакции и может остаться после отката. Изменения
  между двумя замерами с полным возвратом и действия внешнего агента не наблюдаются.
  Не меняйте локальную копию в ходе операции; после внешнего изменения запрашивайте новый срез.

## Подробности и измерения

- [Схемы и границы поддержки](openapi.md) · [AST, Git, CI и предлагаемая связь](dependencies.md)
- [Поиск и компактная передача](next-step.md) · [Выбор проверки и перенос опыта](experience.md)
- [Методика](protocol.md) · [Локальная эксплуатация](operations.md) · [Сопоставление архитектур](landscape.md)
