# E6 · локальная эксплуатация

Оставляем SQLite и журнал схемы 3. Для продолжения задачи `list` теперь идёт
от границы страницы по `(workspace, seq)`. Наличие более новой ревизии проверяется
по индексу задачи до курсора снимка, а **не** до границы страницы. Так одна
задача не возвращается под старой ревизией. Состояние до пересмотра и поиск
подстроки ограничены ревизиями этой задачи. Для отрицательного запроса по всей
истории всё равно нужен обход. Это не новый полнотекстовый индекс.

## Установка и первая передача

PowerShell из корня Next, Python 3.11+ с локальными `pip`, `setuptools>=68` и
`wheel` для сборки. Глобальный профиль и исходный каталог не меняются.
Для готового wheel пропустите копирование и сборку, задайте путь к wheel сами.

```powershell
$repo = (Get-Location).Path
$scratch = (New-Item -ItemType Directory -ErrorAction Stop -Path (Join-Path ([IO.Path]::GetTempPath()) ("cn-e6-" + [guid]::NewGuid().ToString("N")))).FullName
$pkg = Join-Path $scratch package
New-Item -ItemType Directory -Path "$pkg/continuum_next","$scratch/demo" | Out-Null
Copy-Item README.md,pyproject.toml -Destination $pkg
Copy-Item continuum_next/*.py -Destination "$pkg/continuum_next"
python -B -I -m pip --isolated wheel --no-build-isolation --no-index --no-deps --wheel-dir $scratch $pkg
if ($LASTEXITCODE) { throw "wheel" }
python -B -I -m venv "$scratch/env"
if ($LASTEXITCODE) { throw "venv" }
$py = Join-Path $scratch env/Scripts/python.exe
& $py -B -I -m pip --isolated install --no-index --no-deps (Get-Item "$scratch/*.whl").FullName
if ($LASTEXITCODE) { throw "install" }
Set-Content -LiteralPath "$scratch/demo/pyproject.toml" -Encoding ascii -Value "[tool.demo]"
Push-Location "$scratch/demo"
$cn = @("-B", "-I", "-X", "utf8", "-m", "continuum_next", "--auto", "--home", "$scratch/profile", "--json")
$signals = "$repo/examples/suggestions.json"
$id = (& $py @cn --actor qa new Inventory --version v1 --objective Check --next Plan | ConvertFrom-Json).id
& $py @cn --actor qa claim $id --rev 1
$p = & $py @cn --actor qa suggest $id --signals $signals | ConvertFrom-Json
$p | Select-Object groups,candidates,skipped | ConvertTo-Json -Depth 12
```

`suggest` не публикует гипотезу. Сверьте основание, условия, неподтверждённое
предположение, ошибки и состав **всей** группы. В примере группа 0 — сигналы
0, 3, 4; отдельный замер задержки не выбираем. Только после проверки:

```powershell
& $py @cn --actor qa save $id --rev $p.revision --signals $signals --accept $p.digest --group 0 --result Checked --next "Review latency"
$page = & $py @cn --actor reader list --lease available | ConvertFrom-Json
$chosen = $page.tasks[0]   # только в этом одноцелевом примере
$packet = & $py @cn --actor reader show $chosen.id | ConvertFrom-Json
$packet.claims | Select-Object id,test,state,requires
```

Агенту: найдите свою задачу, проверьте `next_step` и предыдущие попытки.
`show` даёт историю, а не разрешение на действие. Для применения запросите
`context --task ID --for-use --version V --conditions C`; не используйте
`proposed` как подтверждение. При конфликте перечитайте состояние и предложения,
не подставляйте новую ревизию под старое решение.

С уже установленным MCP: `continuum_bootstrap` → `continuum_handoff` до конца
страниц (фиксируйте ревизию и `watch_digest`, если он выдан) →
`continuum_context(for_use=true)`. Для записи на арендованной задаче просмотрите
`continuum_suggest` и передайте в `continuum_accept_suggestions` те же сигналы,
`bindings`, ревизию, выбранные группы и отпечаток **MCP**, не отпечаток CLI.

**Исправление связи после переименования.** Владелец сверил, что новая проверка
реализует прежний критерий. Карта отдельная, не меняет входной отчёт и не
публикуется автоматически. Если ошибочное основание уже сохранено, сначала
зарегистрируйте его явный [отзыв](../suggestions.md), не редактируйте журнал.

```powershell
& $py @cn --actor reader claim $chosen.id --rev $chosen.revision
$claim = ($packet.claims | Where-Object test -eq test_count).id
$binding = @{check="renamed_count";source="ci:export-44";conditions="linux";project_version="v1"}
ConvertTo-Json -InputObject @($binding + @{output="3 passed in 0.41s"}) | Set-Content renamed.json -Encoding ascii
ConvertTo-Json -InputObject @($binding + @{claim=$claim}) | Set-Content owner.json -Encoding ascii
$argsReport = @("--signals","renamed.json","--bindings","owner.json")
$q = & $py @cn --actor reader suggest $chosen.id @argsReport | ConvertFrom-Json
$q.candidates | ConvertTo-Json -Depth 10
# После просмотра: тот же claim, manual_binding и выбранная группа 0.
& $py @cn --actor reader save $chosen.id --rev $q.revision @argsReport --accept $q.digest --group 0 --result Rebound --next Continue
& $py @cn --actor qa show $chosen.id
```

Стенд запускает каждый вызов в отдельном процессе. До первой успешной передачи:
три команды подготовки и шесть команд CLI (создать, взять, просмотреть, сохранить,
найти без ID, прочитать). Исправление — ещё четыре CLI. Подготовка файлов и
ручная проверка не посчитаны как команды продукта. Это не замер минут человека.

## Резервирование, возврат, удаление

Остановите писателей. Не переносите один файл SQLite при активном WAL.
Укажите новые пути для `backup` и `upgrade`. Отпечаток `anchor` относится к
одному workspace в конкретной версии, не удостоверяет автора. Храните его
отдельно. Пример для выделенного профиля:

```powershell
$workspace = (& $py @cn project | ConvertFrom-Json).workspace
$before = & $py @cn audit | ConvertFrom-Json
& $py @cn backup "$scratch/backup.db"
$local = @("-B","-I","-m","continuum_next","--workspace",$workspace,"--json")
& $py @local --db "$scratch/backup.db" upgrade "$scratch/copy.db"
& $py @local --db "$scratch/copy.db" reindex --staged
& $py @local --db "$scratch/copy.db" audit --anchor $before.anchor --diagnostics
Pop-Location
```

При потере индекса чтение должно перейти к журналу. После восстановления
проверьте `index_ready`, число событий, `anchor` и нужные решения. До завершения
проверок не переключайте писателей. Для возврата используйте старый клиент с
нетронутым оригиналом. Если на копии уже появились новые записи, они **не**
переносятся назад: сохраните обе ветви, разберите расхождение вручную.
Не смешивайте версии писателей даже на схеме 3: оба проверенных клиента 2.5
закрыли задачу с обязательным выводом без доказательств. Новый клиент читает
это как `completion=unverified`, одного `status=done` недостаточно.

Только для одноразового каталога выше (включая его профиль, venv и тестовые копии):

```powershell
$demo = Get-Item -LiteralPath $scratch -ErrorAction Stop
$tempRoot = (Get-Item -LiteralPath ([IO.Path]::GetTempPath())).FullName.TrimEnd('/','\')
if ($demo.Parent.FullName -ne $tempRoot -or $demo.Name -notmatch '^cn-e6-[a-f0-9]{32}$' -or $demo.LinkType) { throw "unexpected path" }
Remove-Item -LiteralPath $demo.FullName -Recurse -ErrorAction Stop
```

## Стенд и измерения

Из корня снимка кандидата. `BASE`, `START` — отдельные чистые деревья из
[плана](../../artifacts/cn-next-01/plan.json), `HISTORY` — локальный клон с
этими объектами Git и ревизиями `6504286` и `c9eef0b`. `OUT` — новый пустой
внешний каталог. Интерпретатор с `psutil` даёт замеры RSS и чтений процесса,
при отсутствии счётчиков пишется `null`. Ни одна команда стенда не принимает
путь к рабочей базе. Серии старых клиентов на 10 000 задачах могут идти долго.

```text
python -B -X utf8 -m unittest discover -s tests -p "test_cn_ops*.py" -v
python -B -I -X utf8 experiments/cn_ops_scale.py --repo BASE --output OUT/scale-base.json
python -B -I -X utf8 experiments/cn_ops_scale.py --repo START --output OUT/scale-start.json
python -B -I -X utf8 experiments/cn_ops_scale.py --repo . --output OUT/scale-candidate.json
python -B -X utf8 -m experiments.cn_ops --history HISTORY --output OUT/operations.json
python -B -X utf8 -m experiments.cn_ops_check OUT
```

Источник — SHA-256 по отсортированным именам модулей, разделителю NUL и сырым
дайджестам `continuum_next/*.py`. Проверка сверяет хеши кода и драйвера,
якоря журналов, результаты чтения, размеры выборок, исходы гонок и пересчитывает
квантили. [Протоколы и числа](../../artifacts/cn-next-01/e6/README.md).

## Когда нужен сервер

Для одного локального владельца оставляем SQLite. Гонка за одну ревизию
должна давать одного победителя **при любой СУБД**. Отдельно проверяем
случай длительного удержания блокировки писателем: он влияет и на независимые
записи. Не путайте конфликт ревизии с истечением времени ожидания блокировки.

`experiments.cn_ops_sync.transfer` — лабораторный прототип между двумя
доверенными автономными базами одного формата, только `e6-sync`. Перед первым
обменом согласуется пустой `Prefix()`. Возвращаемый номер и хеш всего префикса
запоминают только после COMMIT. При потере ответа допустима повторная доставка.
Проверяем каждое событие, включая локальный хвост; принимаем только продолжение
в порядке исходных `seq`. Даже независимые новые задачи на разных сторонах
могут конфликтовать: `seq` входит в событие. Нет автоматического слияния,
перенумерации или удаления. Платим за сравнение префиксов и полный replay
проекции при непустом продолжении под блокировкой получателя. В прототипе нет
сети, авторизации, переноса профилей, watch или доверия к произвольному импорту.
Не подключать его к CLI/MCP по умолчанию.

Сервер стоит отдельно испытать, если нужны независимые команды, запись с
нескольких машин или регулярно превышается локальное ожидание блокировки.
Серверную СУБД здесь не измеряли; выигрыша по времени не заявляем. Для пилота
потребуются идентичности пользователей и сервисов, доверенная привязка
к команде и проекту, проверка доступа на чтение, добавление и подтверждение
по отдельности (с запретом самоутверждения там, где он нужен). Фильтрация
по команде нужна и для поиска, кэшей, выгрузок, резервных копий и истории.
Сохранить проверку ревизии, идемпотентность и атомарность решений. В отдельном
журнале аудита хранить субъект, разрешение или отказ, проект, событие, исходный
и итоговый отпечатки, причину и время, без тел исходников и секретов. `actor`
и `workspace` — метки, не доказательства личности и полномочий.
