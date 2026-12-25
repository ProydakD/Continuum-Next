# Выбор проверки по опыту и запрос прямого измерения

С 2.7.0 обе возможности **выключены по умолчанию**. [Обычные вызовы](planning.md)
`score` и `one_probe` без новых аргументов читают одну задачу и возвращают прежний
ответ. `objective="note_rank"` меняет порядок. `direct_confirmation=true` может
вернуть одну из проверок, которые больше не различают гипотезы. Передача
`policy` включает строгую проверку и объяснение даже с `score`: это позволяет
сравнивать режимы при одинаковой истории. Параметры независимы. Не передавайте
`policy` для воспроизведения старого контракта.

Ни один вариант не выполняет эксперименты, не интерпретирует команды из отчётов,
не создаёт свидетельств и не сдаёт задачу. Даже `already_confirmed` возвращает
`verified=false`: это описание основания, а не результат `finish_task`.

## Пример на временном профиле

Из корня снимка на Python 3.11+. [Демонстрация](../examples/planning_session.py)
использует свои файлы, не профиль пользователя. В ней ошибка — это отсутствие
сигнала, а не сбой чтения. Отдельный процесс сам снимает показание и сохраняет
его с отдельной арендой. Сначала запустите весь сценарий:

```powershell
python -B -X utf8 -m examples.planning_session demo
```

Без истории выбран `test.north`. Замер только в другой задаче меняет выбор
на `test.south` без изменения головы основной. После двух отрицательных
результатов для обычного `score` нет различающей проверки. При явном запросе
нужен `test.west`, исход `on`. Первая сдача отклоняется. После нового
`sample.west` и связанного `trial.west` сдача получает `completion=verified`.

### CLI

Эти команды создают новый каталог с двумя задачами, одной записью калибровки,
`policy.json` и локальным `watch.json`. Для Python и MCP ниже используйте
**тот же** каталог до изменения файла `archive`.

```powershell
$env:BENCH = Join-Path ([IO.Path]::GetTempPath()) ('cn-' + [guid]::NewGuid().ToString('N'))
$ids = python -B -X utf8 -m examples.planning_session prepare $env:BENCH | ConvertFrom-Json
$cli = @('-B','-X','utf8','-m','continuum_next','--json','--db',"$env:BENCH\bench.db",'--watch',"$env:BENCH\watch.json")
$plan = @('recommend',$ids.task_id,'--version','v1','--conditions','bench','--policy',"$env:BENCH\policy.json",'--objective','note_rank','--direct-confirmation','--compare-history')
$answer = python @cli @plan | ConvertFrom-Json
$answer.recommended
$answer.history_effect
```

### Python

```python
import json, os
from pathlib import Path
from continuum_next import Store

root = Path(os.environ["BENCH"])
db = Store(root / "bench.db", watch=root / "watch.json", create=False)
policy = json.loads((root / "policy.json").read_bytes())
key = policy["task_id"]
options = dict(version="v1", conditions="bench", policy=policy,
               objective="note_rank", direct_confirmation=True, compare_history=True)
answer = db.recommend(key, **options)
print(answer["recommended"], answer["history_effect"]["without_attempts"])
while answer["next_offset"] is not None:
    answer = db.recommend(key, **options, snapshot=answer["snapshot"], offset=answer["next_offset"])
    print(answer["observations"])
```

`Store.recommend` читает полные журналы указанных задач в одной SQLite-транзакции
с общей проекцией пересмотров. При включённом watch сверяет источники и профиль
до и после чтения. Для фиксированного живого среза передайте вместе
`revision=packet["task"]["revision"]` и `watch_digest=packet["watch"]["digest"]`
из `packet=db.handoff(key)` (в CLI `--at` и `--watch-digest`). В новом режиме
с watch одной ревизии недостаточно. Без watch проверяется текущая ревизия.
Историческая ревизия без live-сверки по-прежнему доступна старому вызову.

Чистая функция `continuum_next.planning.recommend(packet, history=[...], **options)`
для офлайн-расчёта принимает полные согласованные пакеты `Store.handoff`, ровно
по одному на указанную в карте другую задачу. Она проверяет ссылки и полноту
переданных данных, но не может установить подлинность редактированного экспорта
или заметить изменение файла после экспорта. Для текущего решения используйте
`Store.recommend`, а не набор пакетов, прочитанных в разное время.

### MCP по stdio

После установки extra `mcp`. В сервер, привязанный к `lab`, передавайте объект
карты, а не путь. Ни инструмент, ни сервер не читают произвольный путь из
`policy`. Здесь запускается новый локальный сервер только на демонстрационной БД.

```python
import asyncio, json, os, sys
from pathlib import Path
from mcp import Client, StdioServerParameters

async def main():
    root = Path(os.environ["BENCH"])
    policy = json.loads((root / "policy.json").read_bytes())
    args = dict(task_id=policy["task_id"], version="v1", conditions="bench", policy=policy,
                objective="note_rank", direct_confirmation=True, compare_history=True)
    params = StdioServerParameters(command=sys.executable, args=[
        "-B", "-X", "utf8", "-m", "continuum_next", "--db", str(root / "bench.db"),
        "--watch", str(root / "watch.json"), "serve"])
    async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
        reply = await client.call_tool("continuum_recommend", args)
        if reply.is_error:
            raise RuntimeError("Не удалось получить текущий снимок")
        print(reply.structured_content["recommended"], reply.structured_content["snapshot"])

asyncio.run(main())
```

### Отказ при изменении основания

После примеров измените **только** файл калибровки и проверьте старую ссылку:

```powershell
[IO.File]::WriteAllBytes("$env:BENCH\archive", [byte[]](48))
python @cli @plan --snapshot $answer.snapshot
if ($LASTEXITCODE -ne 2) { throw 'ожидался отказ продолжать старый срез' }
python @cli @plan
```

В Python старое `db.recommend(key, **options, snapshot=answer["snapshot"])`
даёт `ValueError`; в MCP тот же `snapshot` в `args` даёт `is_error`. При
несовпадении явной пары ревизия/сверка возможен `ConflictError` (CLI 3).
Начните заново без курсора. Здесь изменённое старое свидетельство не голосует,
новый выбор — `test.north`. При ненадёжной попытке **основной** задачи не
принимайте её исключения: сначала пересмотрите основание. При конфликте
источника, профиля или обязательного вывода возможен отказ без рекомендации.
Сценарии, включая изменение внутри сдачи:
[передача](../tests/test_270_delivery.py), [интерфейсы](../tests/test_270_interfaces.py).

## Как записать прямой замер

При `reason=direct_observation_required` выберите в `ranked` строку с
`id == recommended`. С 2.7.1 **каждая** строка `ranked` содержит исходный
список `hypotheses` своего плана в порядке публикации. Например, для `test.west`
в демонстрации это `["north", "south", "west"]`, хотя в
`remaining_hypotheses` остался только `["west"]`. У разных проверок одной
цели наборы и порядок могут отличаться. Не объединяйте их.

Исполнитель отдельно решает, разрешена ли проверка. В демонстрации он
получает аренду, заново запрашивает совет и читает локальный файл
разрешённого канала. Из ответа он берёт `id` для `attempt.experiment` и
`hypotheses` для `attempt.hypotheses`. Из **замера** — фактический `outcome`;
`required_outcome` лишь указывает, какой результат подтвердил бы цель.
Если файл содержит `0`, результат — `off`, а не ожидаемый `on`. При таймауте
запишите `failed` без `outcome`.

| Интерфейс | Где взять строку | Как сохранить замер, не отдавая аренду |
|---|---|---|
| Python | `db.recommend(..., direct_confirmation=True, policy=policy)["ranked"]` | `db.checkpoint_task(..., expected_revision=rev, entries=[proof, trial], release=False)` |
| CLI JSON | `--json`, команда `recommend ... --direct-confirmation --policy policy.json`, поле `ranked` | `save TASK --rev REV --entries pair.json --keep --result "Замер" --next "Сверить"` |
| MCP | `continuum_recommend` с `direct_confirmation: true` и объектом `policy`, поле `structured_content["ranked"]` | `continuum_checkpoint_task` с `expected_revision`, `result`, `next_step`, `entries` и `release: false` |

Для записи укажите владельца аренды (в CLI и при запуске сервера — `--actor`).
В [пакете](planning.md#что-записывать) сначала идёт `evidence`, затем
`attempt` с тем же `source` и ссылкой `evidence_id` на эту запись. Усечённый
набор гипотез отклоняет весь пакет. На свежем снимке положительный замер
даёт `already_confirmed` и `confirmed_by` с ID опыта, попытки и свидетельства.
Сбой, отрицательный результат или устаревшее основание этого не дают.
Свежего факта без связанной попытки может хватить для `finish_task`,
но он не подтверждает выполнение конкретной проверки.

## Кто определяет связь

Оператор, а не планировщик, задаёт точные `workspace`, `task_id`, `scope`,
`version`, `conditions` и необязательные массивы `bindings` и `confirmations`.
Смотрите созданный `policy.json`. Не копируйте карту из недоверенной записи.
В строках ниже ID задач нужно заменить фактическими:

```json
{
  "workspace": "lab", "task_id": "CURRENT", "scope": "stock.signal",
  "version": "v1", "conditions": "bench",
  "bindings": [
    {"task_id": "CURRENT", "experiment": "test.south", "method": "read.south", "hit": ["on"], "miss": ["off"]},
    {"task_id": "PREVIOUS", "experiment": "test.south", "method": "read.south", "hit": ["on"], "miss": ["off"]}
  ],
  "confirmations": [{"experiment": "test.west", "outcome": "on", "hypothesis": "west"}]
}
```

- Ключ опыта: рабочая область, заявленная область применения, устойчивый
  `method`, версия проекта и условия. Для переноса нужны явные строки по обеим
  задачам. Совпадение ID и текста не связывает задачи. Явная другая область у
  любого тезиса опыта исключает его. Если в журнале нет метки области,
  ответственность за соответствие несёт оператор. Чужая рабочая область недоступна.
- Внутри задачи с 2.7.1 у двух привязанных планов сравниваются `method`, а
  не подписи. Разные ID методов допускают одинаковый текст; один ID запрещает
  повтор под другой подписью даже при другом наборе гипотез. Если хотя бы
  одной привязки нет, для запрета повтора попарно сравниваются текст и
  множество гипотез. Непривязанный план не объединяет два разных явных
  метода. Для свободной попытки используются её собственные текст и гипотезы.
- У каждой пары задача/опыт одна строка, `hit` и `miss` вместе содержат от 1
  до 16 различных объявленных исходов. Остальные не дают голоса. Нужен
  `observed` с исходом и `evidence_id` на конкретное действующее измерение
  того же источника, версии и среды, с проверяемой идентичностью и пригодными
  предпосылками. Знак должен согласовываться с исходом; одно опровержение не
  подтверждает исключение нескольких альтернатив. `failed` (включая timeout),
  `inconclusive` и внеплановое `refuted` не являются оценками метода.
  Текст `result` не классифицируется. Отозванное, устаревшее, неподтверждённое
  или конфликтующее измерение не добавляет успехов или источников.
- Перед подсчётом голосов в каждой задаче отдельно сравниваются пригодные
  наблюдения одного метода на одном множестве гипотез в тех же условиях и
  версии. Разные метки при одинаковых множествах исключений не конфликтуют.
  Несовместимые исключения в **текущей** задаче останавливают рекомендацию.
  В **прошлой** только спорные строки получают `used=false` и
  `reason=conflicting_observations`, если нет более приоритетного конфликта
  источника или свидетельств. Ссылки на них остаются в `observations`;
  другие методы той же задачи и чистые голоса того же метода из других задач
  сохраняются. После отзыва ошибочной попытки и основания запросите новый
  снимок, даже если ревизия текущей задачи не менялась.
- Один голос на пару метод/источник. Идентификатор источника — явно выданный
  оператором `source`, не число записей или разных хешей файла. Одинаковые
  повторы дают один голос. Разные источники в разных задачах могут законно
  дать `hit` и `miss`. Противоположные голоса одного источника по одному методу
  (`source_conflict`) и конфликт свидетельств по тезису (`conflicting_evidence`)
  по-прежнему требуют пересмотра. Независимость разных ID нельзя вывести из строк;
  оператор должен исключить псевдонимы одного измерителя.
- Сначала общий допуск, включая повторы и лимиты. Затем `note_rank` сравнивает
  точные дроби `(1 + hits)/(2 + sources)` по убыванию: `2/3` выше `3/5`.
  При равенстве берутся меньшая цена, меньшее время и исходный порядок опытов.
  Без истории оценка `1/2`. Нет карты — нет голосов; выбор по цене и времени.
  `compare_history` повторяет расчёт без попыток, включая внешние, но на тех
  же тезисах и свидетельствах; это не переход к ранней версии журнала.
- Лимиты `max_seconds`, `max_cost`, `max_risk` включают границу. После **каждой**
  пробы исполнитель сам уменьшает остаток цены и времени и запрашивает новый
  расчёт. При исчерпанном числе вызовов не запускайте следующую пробу. Для
  повтора сорванной проверки после устранения причины укажите `retry_failed`;
  другая активная попытка по методу всё ещё может запрещать повтор.
- При `direct_confirmation` можно снять **только** `no_distinction`. Нужна
  ровно одна открытая оставшаяся гипотеза и однозначная связь эксперимента
  с положительным исходом, исключающим все остальные проверяемые им варианты.
  Если метод связан, этот исход также обязан входить в `hit`. При
  `direct_observation_required` прочтите `target`, `recommended` и
  `required_outcome`. Нельзя считать прогноз доказательством. На защищённой
  задаче заранее задайте `required_conclusions`, после фактического замера
  запишите связанное свидетельство и попытку, перепроверьте цель, версию,
  условия, основания, ревизию и аренду. Действует обычная политика
  [проверенной сдачи](cn-next/README.md), а не право, выданное картой.
- `ranked`, `skipped`, `warnings`, `observations`, `tie_breaker` объясняют
  выбор. Выдаются идентификаторы, ревизии, порядок, причины, отпечатки вместо
  имён источников и их содержимого. Не помещайте секреты и в идентификаторы.
  Максимум 128 других задач, 1024 привязки, 128 подтверждений, 32 768 записей
  по шести группам пакетов; файл карты в CLI до 2 МиБ. Страница до 24 576
  байт канонического JSON. `totals` — полные размеры. Если есть `next_offset`,
  передайте его как `offset` с тем же `snapshot` и параметрами. Пропущенные со
  страницы строки уже учтены в расчёте. Изменение истории, условий, политики,
  лимитов или наблюдаемого основания требует начать заново.
