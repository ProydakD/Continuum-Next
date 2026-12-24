# Проверка и продолжение 2.7.0

Выполнены P1–P5. Невыданных назначений нет. **Не перезапускать читателей** для
пересчёта, дополнения расхода или исправления ответа. Отсутствуют токены,
тариф/цена, независимые проекты для подтверждающей серии, живая разработка.
Сводные результаты [в отчёте](REPORT.md), принятые ограничения [в анализе](ANALYSIS.md).

## 1. Без сети, модели, закрытой панели и пользовательских баз

Команды PowerShell из корня текущего проекта; на Linux заменить `py -3.12`
на `python3.12`. Для побайтовой сверки статистик рекомендован Python 3.12.7.
Оригиналы отчётов не перезаписываются. Проверяются SHA-256, журналы обоих
этапов, регрессии, первичные расчёты, судейские записи, независимый D2 и
согласованность повторного P4. Работать **без** `-O`. Git нужен для rebuild,
а не для recount.

```powershell
$ErrorActionPreference = 'Stop'
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw "exit $LASTEXITCODE" } }
$a = (Resolve-Path artifacts/cn-270).Path
$b = (Resolve-Path artifacts/cn-261).Path
py -3.12 -I -B -X utf8 "$a/recount.py"; Check-Exit
py -3.12 -I -B -X utf8 "$a/rebuild.py" --check-checkout; Check-Exit
py -3.12 -I -B -X utf8 "$a/compatibility.py"; Check-Exit
py -3.13 -I -B -X utf8 "$a/bare_client.py"; Check-Exit
```

`rebuild.py` восстанавливает базу из Git-объекта 49c286b, затем в отдельных
папках проверяет и применяет **оба** `source.patch` по порядку. Никакого
reset/checkout рабочей копии. Опция `--check-checkout` предназначена для
сверки до следующих правок; без неё проверяется только восстановление.
`bare_client.py` использует venv/ensurepip и локальный wheel без загрузок.
[Пример вывода](checks/bare-313.json). Команды исходных прогонов:
[Windows](checks/candidate270/windows/commands.jsonl),
[Ubuntu](checks/candidate270/ubuntu/commands.txt),
[серии](protocol/execution/commands.jsonl). Хеши stdout/stderr в реестре до
нормализации CRLF; пустые потоки и полные установочные логи не дублированы.
При переносе сохранять исходные байты, включая контрольные журналы Windows
и [правила Git](../.gitattributes).

## 2. Проверить реальные установки и воспроизвести D1

Нужны комплект в `.work`, доступные пакеты Python и Node 24 для проверки
локального адаптера. Ниже новый внешний каталог на каждый повтор. Конкретные
версии исходного прогона: [обычная установка](checks/candidate270/windows/versions.stdout)
и [wheel с extras](checks/candidate270/windows/installed-versions.stdout).
Имена папок заданы неизменённым D1. Для исходной 2.6.0 в Ubuntu воспроизводился
отдельный сбой быстрых пересозданий ветки; это не критерий успеха кандидата.

```powershell
$kit = (Resolve-Path .work/Continuum-Next-2.6.1-2.7.0).Path
$work = Join-Path $env:TEMP ('cn-rerun-' + [guid]::NewGuid().ToString('N'))
py -3.12 -I -B -X utf8 "$a/rebuild.py" --export $work; Check-Exit
$tag = (Get-Content "$a/candidate270.snapshot.json" -Raw -Encoding utf8 | ConvertFrom-Json).sha256
$wheel = "$a/continuum_next-2.7.0-py3-none-any.whl"
$fixWheel = "$b/continuum_next-2.6.1-py3-none-any.whl"
foreach ($spec in @(
    @{dir='env260'; package="$work/base260[ast,mcp]"},
    @{dir='installed-fix261'; package="$fixWheel[ast,mcp]"},
    @{dir='plain-candidate270'; package=$wheel},
    @{dir='installed-candidate270'; package="$wheel[ast,mcp,pilot]"}
)) {
    $envPath = Join-Path $work $spec.dir
    py -3.12 -m venv $envPath; Check-Exit
    & "$envPath/Scripts/python.exe" -I -m pip install $spec.package; Check-Exit
    & "$envPath/Scripts/python.exe" -I -m pip check; Check-Exit
}
$py = "$work/installed-candidate270/Scripts/python.exe"
& $py -I -m pip install numpy; Check-Exit
& $py -I -B -X utf8 "$kit/verify.py"; Check-Exit
foreach ($item in @(
    @{tag='base260'; env='env260'; stage='before'},
    @{tag='fix261'; env='installed-fix261'; stage='after'},
    @{tag='candidate270'; env='installed-candidate270'; stage='after'}
)) {
    $name = $item.tag
    $interp = "$work/$($item.env)/Scripts/python.exe"
    Push-Location "$work/$name"
    try {
        & $interp -B -X utf8 "$kit/verify.py" --repo . --stage $item.stage --out "$work/$name.json"; Check-Exit
        & $interp -B -X utf8 -m unittest discover -s tests -v; Check-Exit
        foreach ($experiment in 'cn_openapi','cn_panel','cn_delivery') {
            & $interp -B -X utf8 -m "experiments.$experiment"; Check-Exit
        }
    } finally { Pop-Location }
}
& $py -I -B -X utf8 "$kit/verify.py" --repo "$work/installed-candidate270/Lib/site-packages" --stage after --out "$work/from-wheel.json"; Check-Exit
Copy-Item "$a/candidate270.snapshot.json" -Destination $work
New-Item -ItemType Directory -Path "$work/run-candidate270","$work/d1" | Out-Null
Copy-Item -LiteralPath $wheel -Destination "$work/run-candidate270"
Copy-Item "$a/d1/acceptance.py","$a/d1/plan.json" -Destination "$work/d1"
Push-Location "$work/d1"
try { & $py -I -B -X utf8 acceptance.py run repeat01; Check-Exit } finally { Pop-Location }
```

Для повторной **сборки** вместо подмены входа D1:
`& $py -I -m pip wheel --no-deps --wheel-dir "$work/fresh-wheel" "$work/candidate270"; Check-Exit`.
У нового архива могут отличаться времена ZIP, сравнивать прежде всего модули
с перечнем. Исходный D1 привязан к выданному wheel. Отдельно
[его вывод](d1/REPORT.md), [первый этап](../cn-261/RESUME.md),
[действительный пример Python/CLI/MCP](../../docs/planning-experience.md).

## 3. Программы P3, P4 и записи P5

После предыдущих блоков PowerShell. P3 можно запустить без модели и
подключения к частному проекту. При повторном `run` **того же плана** готовые
проекты не переисполняются. После изменения хотя бы одного из входов — новый
каталог и новый план. Это будут регрессионные измерения на раскрытых случаях.

```powershell
Push-Location "$work/candidate270"
try {
    & $py -B -X utf8 -m examples.planning_session demo; Check-Exit
    foreach ($series in 'development','holdout') {
        $jobs = if ($series -eq 'holdout') { 6 } else { 2 }
        $pub = "$work/$series-public"
        $paths = @('--run',$pub,'--private',"$work/$series-private",'--fix261',"$work/fix261")
        & $py -B -X utf8 -m experiments.cn_trials prepare --series $series --seed 27061224 --jobs $jobs @paths; Check-Exit
        & $py -B -X utf8 -m experiments.cn_trials run @paths; Check-Exit
        & $py -B -X utf8 -m experiments.cn_trials.metrics $pub --out "$pub/metrics.json" --report "$pub/report.md"; Check-Exit
    }
} finally { Pop-Location }
```

В любой момент на исходных данных: `py -3.12 -B -X utf8 -S -m experiments.cn_trials.metrics "$a/trials" --out "$work/new.json" --report "$work/new.md"; Check-Exit`
из корня с 2.7.0. Для независимого пересчёта отдельной серии, например P3:
`py -3.12 -I -B -X utf8 "$a/d2/recount.py" "$a/trials" --registration "$a/protocol/p3-registration.json" --out "$work/d2-new.json"; Check-Exit`.
Команда из раздела 1 уже повторяет это для всех серий, включая отрицательные
контроли. `source_review.py` заново проверяет синтетические данные, `cost_paths.py`
выводит траектории; оба печатают результат, не вызывая агентов.

**P4**: только на локальном разрешённом входе. Каталог `fixtureB` вне поставки,
не переносить его или закрытую сборочную программу в комплект. Повторять
`plan` только с новым OUT, продолжать `run` только с исходным планом и INPUT.
После очистки временного хранилища при необходимости нужно заново подготовить
вход [по схеме](../../docs/cn-next/local-pilot.md) и зарегистрировать новую
серию. Для автономного пересчёта прежнего опыта INPUT не нужен.

```powershell
$lab = 'C:\Users\User\AppData\Local\Temp\cn27-e28478a4'
$panel = "$lab/c3/fixtureB"
if (-not (Test-Path -LiteralPath "$panel/index.json")) { throw 'Required: authorized sanitized INPUT' }
Push-Location "$work/candidate270"
try {
    & $py -B -X utf8 -m experiments.cn_local_pilot plan $panel "$work/p4" --candidate $tag; Check-Exit
    & $py -B -X utf8 -m experiments.cn_local_pilot run $panel "$work/p4"; Check-Exit
    & $py -B -X utf8 -m experiments.cn_local_pilot recount "$work/p4"; Check-Exit
    & $py -I -B -X utf8 "$a/prefix_review.py" "$work/candidate270" $panel "$a/auctiongate" "$work/prefix.json"; Check-Exit
} finally { Pop-Location }
```

**P5**: текущие 24/24 зарегистрированы и оценены. В закрытой лаборатории можно
проверить судью на **копиях** без повторного назначения, если сохранён корень
оператора: `& $py -I -B -X utf8 "$a/session_review.py" "$lab/exp-candidate270/p5-private"; Check-Exit`.
Из исходной папки, без него:

```powershell
Copy-Item -LiteralPath "$a/sessions" -Recurse -Destination "$work/review-sessions"
py -3.12 -B -X utf8 -m experiments.cn_sessions recount "$work/review-sessions" --plan-sha 8280067904f2632cfb2598e1fe1fe7749b6d1f1ac2fdb231ff8fb302e3a461e5; Check-Exit
```

Для **нового** опыта сначала нужны независимые проекты, изоляция, отдельный
план и официальные счётчики по всем вызовам, включая неудачи. Команды оператора
и статусы возобновления — [протокол](../../docs/cn-next/sessions.md).
Выборка уже раскрыта; нельзя выдавать те же задания заново за новые данные.
Не повторять оплаченные попытки с неопределённым исходом. Старые пропуски
стоимости могут быть дополнены лишь из подлинных показаний с привязкой к
назначению и объёму, а не оценкой по длине текста.

## 4. Откат

Сначала перестать передавать `policy`, `direct_confirmation` и `note_rank`.
Обычный вызов остаётся совместимым, новой схемы БД нет. Для отката установки
прекратить запись, сохранить текущее состояние отдельно, запустить старый
клиент на копии исходного профиля соответствующей версии, сверить журнал и
только затем решать, переключать ли потребителей. Не открывать единственную
рабочую БД более старым писателем. Изменения после резервирования сами
не сливаются. Здесь пользовательские профили не менялись.

Ниже — проверка поставляемых архивов модулей (не установщик и не бэкап БД).
Только для **отдельной копии**. Git Bash в Windows или `sh` в Linux.
Скрипт сверяет оба хеша и не переписывает оригиналы. Патч `-p2` не следует
путать с `source.patch` для дерева проекта.

```powershell
$bash = 'C:\Program Files\Git\bin\bash.exe'
foreach ($r in $b,$a) {
    $tmp = Join-Path $env:TEMP ('cn-rollback-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    Copy-Item -LiteralPath "$r/BASELINE.zip" -Destination "$tmp/client.zip"
    Push-Location $tmp
    try {
        py -3.12 -I -B -X utf8 "$r/probe.py" client.zip; Check-Exit
        git apply -p2 "$r/DIFF_FILE.patch"; Check-Exit
        py -3.12 -I -B -X utf8 "$r/probe.py" client.zip; Check-Exit
        & $bash "$r/ROLLBACK.sh" client.zip; Check-Exit
        py -3.12 -I -B -X utf8 "$r/probe.py" client.zip; Check-Exit
        git apply -p2 "$r/DIFF_FILE.patch"; Check-Exit
        if ((Get-FileHash client.zip).Hash -ne (Get-FileHash "$r/MODIFIED_FILE.zip").Hash) { throw 'mismatch' }
    } finally { Pop-Location }
}
```
