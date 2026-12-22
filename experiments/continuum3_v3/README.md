# Continuum · стенд переноса опыта

Исследовательский протокол `continuum.transfer/3`, действующая редакция опыта 3.2, ядро **2.3.1**. Это не версия продукта. [Выводы и результаты](../../artifacts/continuum3-v3/README.md) · [точка возобновления](../../artifacts/continuum3-v3/RESUME.md) · [контракт открытых входов](CONTRACT.md). Работа из корня репозитория в PowerShell. Ничего не устанавливать в рабочую память.

## Проверить уже проведённый опыт

Использовались CPython 3.13.9 x64 и исходные LF. Для закрытых планов существенна точная версия Python, а не только совместимость синтаксиса. Ядро берётся из этого репозитория. SQLite, заявки, наблюдения, ветви и каталоги участников временные. Локальной серии достаточно стандартной библиотеки; тесты сериализации и проверка будущего пилота требуют HTTPX 0.28.1. Транспорт первоначального пилота использовал python-dotenv 1.2.2. Для аудита **не нужны** ключи, сетевые запросы, новая индексация пользовательского проекта или работающий MCP.

```powershell
$a = 'artifacts/continuum3-v3'
$mod = 'experiments.continuum3_v3'
python -B -X utf8 -m unittest discover -s experiments/continuum3_v3 -t . -v
python -B -X utf8 -m $mod status "$a/final"
python -B -X utf8 -m $mod check "$a/final"
python -B -X utf8 -m $mod audit "$a/final" --jobs 4
python -B -X utf8 -m $mod report "$a/final" --jobs 4 | python -c "import sys,json; s=json.load(sys.stdin); print(s['paired_history']['H24-H0'])"
python -B -X utf8 -m $mod acceptance "$a/checks/revision-e2"
python -B -X utf8 -m $mod joint "$a/final"
python -I -S -B -X utf8 "$a/checks/recount_all.py" final
python -I -S -B -X utf8 "$a/checks/detail.py" final
```

`status` сверяет версию, план, входы и состав файлов, **не** заменяет `audit`. `check` проверяет конструкцию задач. `audit` проверяет каждый ответ по сохранённому входу, бюджету и наблюдениям; повторно вычисляет итоги и сверяет их с неизменённой печатью. `report` делает тот же аудит перед выдачей JSON. `acceptance` и `joint` проверяют существующие данные, а при отсутствии своего файла впервые выполняют соответствующую локальную проверку. Не удалять записи. Успех CLI — код выхода 0; в PowerShell после каждого критического шага проверять `if ($LASTEXITCODE -ne 0) { throw 'проверка не прошла' }`.

### Предыдущие редакции

После независимой проверки изменились интерпретатор и проверка демонстраций. [Почему](../../artifacts/continuum3-v3/checks/revision-e2/decisions.md). Не заменяйте прежние контрольные суммы или байты текущими. [frozen.py](../../artifacts/continuum3-v3/checks/frozen.py) извлекает проверенный архив во временную папку, вызывает тот же CLI и не умеет запрашивать модель.

```powershell
$f = "$a/checks/frozen.py"
foreach ($s in 'smoke','open','selection','acceptance','check','estimate','pilot') {
    python -I -S -B -X utf8 $f $s --jobs 4
    if ($LASTEXITCODE -ne 0) { throw $s }
}
python -I -S -B -X utf8 "$a/checks/revision-e2/bridge.py" verify
python -I -S -B -X utf8 "$a/checks/replay_model.py"
python -I -B -X utf8 "$a/checks/next_probe.py" check "$a/checks/next-probe.json.gz"
```

`smoke` относится к `smoke-source.zip`; open, selection, acceptance и модельный пилот — к `source.zip`. Флаг `check` в этом вспомогательном скрипте — проверка парной сериализации пилота, `estimate` — его отдельная смета, `pilot` — аудит закрытых 48 ответов. Независимый повтор: [V1](../../artifacts/continuum3-v3/checks/V1/report.md), [проверка условий V2](../../artifacts/continuum3-v3/checks/V2/report.md). `recount_all.py` — дополнительное применение отдельных функций V1 и V2 **координатором**, не новая независимая сессия.

### Свой пробный прогон без сети

Только в **новом** каталоге. При необходимости остановиться после трёх из шести записей:

```powershell
$trial = Join-Path $env:TEMP ("continuum-probe-" + [guid]::NewGuid())
python -B -X utf8 -m $mod prepare $trial --split smoke --salt local-probe-001
python -B -X utf8 -m $mod check $trial
python -B -X utf8 -m $mod run $trial --stop-after 3 --jobs 2
python -B -X utf8 -m $mod status $trial
python -B -X utf8 -m $mod audit $trial
if ($LASTEXITCODE -eq 0) { throw 'неполный опыт принят' }
python -B -X utf8 -m $mod resume $trial --jobs 2
python -B -X utf8 -m $mod audit $trial --jobs 2
```

`prepare` фиксирует версии кода и протокол, соль, публичные примеры, контрольные суммы и закрытые входы судьи. Соль и служебные поля не передаются участнику. `run` разрешён только один раз; `resume` проверяет заполненные позиции и восстанавливает недостающие. В незавершённой серии нужно сохранить путь каталога, `pin.json`, `decision.json` (если есть), записи и `.work/transfer3/checkpoints`. Поблочная печать и отдельные контрольные точки не предназначены для возобновления посреди незафиксированного внешнего вызова. Платный журнал имеет собственное предварительное резервирование. Повторно открывать закрытые данные ради исправления или нового «подтверждения» нельзя.

## Устройство

| Узел | Задача | Материалы |
|---|---|---|
| G, O | два семейства, четыре неразличимых до чтения мира, скрытая проверка всех совместимых объяснений | [генератор](g/README.md), [эталон](o/README.md), [открытые примеры](../../artifacts/continuum3-v3/open/examples.json) |
| Выбор | базовые стратегии, адаптация X, авторы, выключения и стрессы | [контроли](policies.py), [P1](p1/solution.py), [P2](p2/solution.py), [порядок](blocks.py) |
| M, E | точные зависимости, версии источника и проекта, перепроверка, типизированный DSL без произвольного кода | [Store](m/README.md), [язык](e/README.md), [ветви чтения](readers.py) |
| H | 24 первых вопроса и 8 новых из клонов, отдельно собственные траектории | [окна, карта и цена](h/README.md), [генератор графов](h/projects.py) |
| L | изолированные парные входы, резерв, сырой ответ и осмысленная проверка | [симулятор](l/README.md), [закрытый пилот](../../artifacts/continuum3-v3/pilot/README.md) |
| Координатор | регистрация и допуск, привязка файлов, серия, оценки и пример с отзывом | [дизайн](design.py), [исполнение](series.py), [интервалы](uncertainty.py), [пример](joint.py) |

Важное ограничение: это чистые процессы и организационное разделение на общей машине, а не песочница против произвольного кода. Участник H получает один новый процесс на вопрос, а не на каждый узел внутри вопроса. В III отдельный процесс на набор функций одного автора в блоке, повторная загрузка при вызове, проверка фактических аргументов. Доверенный координатор и проверяющий имеют доступ к скрытой истине, авторы до сдачи — нет. Вложенные варианты и повторные чтения не увеличивают число независимых проектов.
