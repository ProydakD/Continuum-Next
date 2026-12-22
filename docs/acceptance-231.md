# 2.3.1 · локальная приёмка 22.12.2026

Для применения нужны `action=use`, конкретная версия и среда, а для переноса по полным основаниям — реальные замеры в разрешённом watch. Ни `done`, ни `current` не означают, что вывод пригоден сейчас. Содержание и полнота заявленных зависимостей остаются ответственностью автора. [Обновление и откат](upgrade-23.md).

Windows, CPython 3.13.9, база Git `6eecc50`. [Команды, отпечатки 35 модулей и коды возврата](../artifacts/acceptance-231/manifest.json). Снимок ядра (SHA-256 компактного отсортированного JSON имя → SHA-256 исходных байтов): `7d350a747dd7dad87a009a41e1d070c2c153276633d77c822ad78e8d77b5bff4`. Локальный `dist/continuum_next-2.3.1-py3-none-any.whl`, SHA-256 `942d85ba18290dd1944d929c16dbff2a8f81a4dd5f33f4e82563bce8fbd956cf`, не опубликован.

| Сценарий | 2.3.0 | 2.3.1 | Доказательство |
|---|---|---|---|
| P1. Только B в B → A полный, переход v1 → v2 → v3 | Задача recheck, правило use | При v1 оба use, дальше оба recheck, путь rule → dep.1. Полная цепочка переживает README, не собственную правку | [Тесты](../tests/test_origin_basis.py), [применимость](applicability.md) |
| Старый индекс и переиздание правила | Неверный True попадает даже во вторую копию | До reindex — чтение из журнала; после результат тот же. Полная цепочка применима. Изменение оригинала после публикации не подменяет закреплённую ревизию | [Сравнение 16 событий, ID и якоря](../artifacts/acceptance-231/upgrade.json), [два клиента](../tools/upgrade_check_231.py) |
| P2. Задача v1 вне Git, измерено только v2/prod | brief use, context recheck, finish отклонён | Без цели и для v1 — recheck без текста, v2/prod — use. Нет частичной приёмки. Общий план без цели не смешивает версии | [CLI, MCP, строгий режим, 1024 байта, разные задачи](../tests/test_focus_version.py), [план](brief-pilot.md) |
| P3. experiment отзывает A, main сверяет одну запись A с областью project | Старое наблюдение use, новое запрещено | В main оба use; в experiment у старого recheck, новый A запрещён. После локального возврата разрешён новый, старому нужна новая сверка. Общий отзыв блокирует обе копии | [Две рабочие копии](../tests/test_review_scope.py), [области](upgrade-23.md#область-пересмотра) |

Обе исходные регрессии из приложения до исправления завершились на `'use' != 'recheck'`, после прошли без правки приложения. Для P3 принят документированный принцип объединения ограничений: проверяется действие отзыва **на момент сверки**, а не на момент последнего чтения. Временный Git-проект с установленным wheel: после каждого из двух коммитов README неполная пара задача/правило дала recheck, полная — use. Незакоммиченная правка источника заблокировала все четыре.

## Проверки

- `python -B -X utf8 -m unittest discover -s tests -v`: 283 теста, 282 успешны, один пропуск внешнего MemPalace/Chroma. Stock Audit 39/39; cold start 80/80. Аудиты release (включая Relay), pilots, comparison 01/02, check-use 10/10 и development_pilot завершены без ошибки. Проверялись сохранённые результаты, без новых запросов моделей.
- `python -B -X utf8 -m tools.upgrade_check`: 11 копий, 12 пространств, 560 событий, 32 отзыва. `python -B -X utf8 -m tools.upgrade_check_231`: БД и готовый индекс созданы **кодом 2.3.0 из Git**. Адресное чтение, поиск, full_scan, применимость, повторное открытие, rebuild, upgrade и возврат старого клиента к исходной копии. Дополнительно БД с 35 событиями и отдельная цепочка из трёх переизданий. Не смешивали версии на одном журнале.
- Поиск: Hit@1 и Hit@5 12/12, нет потерянных предупреждений. brief: 6/6 у каждого из трёх читателей; 12 обращений к записке, 10 к обычному Continuum, 6 к brief. Установленный CLI и обе параллельные stdio-сессии прошли (MCP 2.3.0, 30 инструментов, 8 событий). Номера библиотеки MCP и продукта независимы.
- Дополнительно на CPython 3.12.7: по трём файлам P1–P3 19 успешных, пропущен один stdio-тест (нет дополнительного пакета MCP в этой среде). `tools.upgrade_check_231` и аудиты отбора и читателя v2 прошли. Прямой импорт `tests.test_review_scope` вне discovery не нашёл соседний `test_global_memory`; штатный запуск — `py -3.12 -B -X utf8 -m unittest discover -s tests -p test_review_scope.py -v`, аналогично для `test_origin_basis.py` и `test_focus_version.py`.
- На других ОС, на всех версиях Python, с реальными весами ONNX и производственными данными не проверялось. Длинные цепочки старых правил требуют дополнительного чтения origin. Неизвестные основания и изменения после чтения система не устраняет. [Отдельное исследование на принятом ядре](../artifacts/continuum3-v2/README.md) не входит в пакет.

### Сборка и внешние примеры (PowerShell)

Из корня, включая локальное приложение. Для сборки использовалась отдельная копия только `continuum_next/*.py`, `pyproject.toml`, `README.md`, `LICENSE`. Хеш wheel относится к фактически собранному файлу, не к произвольной версии build toolchain.

```powershell
$review = (Resolve-Path .work/CONTINUUM-2.3.1-3.0/review).Path
python -B -X utf8 "$review/check_23.py"
python -B -X utf8 "$review/check_23.py" --observe-scopes
$env:SOURCE_DATE_EPOCH = '1797926400'
$env:PYTHONHASHSEED = '0'
python -m pip wheel --no-build-isolation --no-deps --wheel-dir dist .
$wheel = (Resolve-Path dist/continuum_next-2.3.1-py3-none-any.whl).Path
Get-FileHash $wheel -Algorithm SHA256
$check = (Resolve-Path tools/check_wheel_23.py).Path
$temp = Join-Path $env:TEMP ("check231-" + [guid]::NewGuid())
python -m venv $temp
$py = Join-Path $temp Scripts/python.exe
Push-Location $temp
& $py -I -m pip install "${wheel}[mcp]"
& $py -I -m pip check
& $py -I -m continuum_next --version
& $py -I -X utf8 $check
Pop-Location
```

### Переход на двух установленных wheel

Дополнительно выполнены команды из инструкции на **локальных установках** 2.3.0 и 2.3.1 вне дерева исходников. [Проверка](../artifacts/acceptance-231/installed.py) создаёт временную синтетическую базу, запускает CLI `audit`, `upgrade`, проверку якоря, `mcp-config` и возврат старого клиента к исходнику. Конфигурация проверяется как JSON, но не устанавливается. [Результат](../artifacts/acceptance-231/installed.json): на новой копии 17 событий после дополнительной записи, при откате исходные 16, тот же якорь и байты файла. Первая версия проверочного скрипта сопоставляла путь со строковым представлением всего словаря, где обратные слеши экранированы; теперь сверяет непосредственно аргументы `--db` и `--workspace` и путь интерпретатора.

```powershell
# $py — интерпретатор отдельного venv с 2.3.1 из предыдущего шага
$oldWheel = (Resolve-Path dist/continuum_next-2.3.0-py3-none-any.whl).Path
$oldDir = Join-Path $env:TEMP ("check230-" + [guid]::NewGuid())
python -m venv --without-pip $oldDir
$oldPy = Join-Path $oldDir Scripts/python.exe
python -I -m pip --isolated --python $oldPy install --no-index --no-deps $oldWheel
python -I -S -B -X utf8 artifacts/acceptance-231/installed.py $oldPy $py
python -I -S -B -X utf8 artifacts/acceptance-231/basis_matrix.py $oldPy $py
```

[Перебор полноты](../artifacts/acceptance-231/basis_matrix.py) на двух установленных клиентах: 2 значения флага задачи × 3 состояния каждого из трёх тезисов A → B → C (нет поля, false, true) = 54 сочетания. Из них 9 полностью подтверждённых цепочек. Сверены каждый узел, итоговое правило и его повторная публикация на v1/v2/v3 при неизменном watch, `current`, применимость, индекс, `full_scan` и якоря. [Результат](../artifacts/acceptance-231/basis-matrix.json): 2.3.0 ошибочно разрешил 72 из 324 проверенных применений правил. На 2.3.1 — 0 расхождений в 648 проверках прежних публикаций до и после перестройки и 324 проверках новых. Отдельно 0 ошибок по 2 916 поузловым сравнениям. Это покрытие комбинаций, не частота ошибки в реальных проектах.

## Архив эксперимента v1

[Сверка с приложением](../artifacts/acceptance-231/archive.json). В отдельной распаковке Git `6eecc50` сверены 621/621 blob до и после, CRLF в Python нет. Все 15 тестов и три аудита, discrepancy, report, check_30 успешны. Обе диагностики совпали как JSON. В четырёх мирах входы B–E одинаковы. В группе разных авторов было 8 слотов, 6 предложений, 0 принятых; в 5 предложениях прогноз не соответствовал своей формуле и совпадал с предыдущим замером. Замена только прогноза расчётом постфактум дала бы 4/8, но 0 полных пар. У одиночного автора изначально была одна полная пара. Старые оценки не менялись.

```powershell
$base = '6eecc5008309d1a850428dd94f898d6e243bb5c0'
$copy = Join-Path $env:TEMP ("history-" + [guid]::NewGuid())
git archive --format=zip -o "$copy.zip" $base
python -m zipfile -e "$copy.zip" $copy
Push-Location $copy
python -B -X utf8 -m unittest discover -s experiments/continuum3 -t . -v
foreach ($k in 'offline','wrong','live') {
  python -B -X utf8 -m experiments.continuum3.runner audit "artifacts/continuum3-$k"
}
python -B -X utf8 -m experiments.continuum3.discrepancy --audit artifacts/continuum3-conflict/results.json
python -B -X utf8 -m experiments.continuum3.report artifacts/continuum3-live
python -B -X utf8 "$review/check_30.py"
Pop-Location
```

На новом ядре защита v1 закономерно обнаружит дрейф. Не заменяйте хеши старой серии и не возобновляйте её.
