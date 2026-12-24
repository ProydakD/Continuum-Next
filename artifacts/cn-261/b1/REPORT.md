# B1 · независимая проверка 2.6.1

**Вердикт: на проверенных входах расхождений нет.** Windows AMD64, CPython 3.12.7. Отдельные установленные пакеты 2.6.0 и 2.6.1 с ast,mcp; исполнение вне репозитория, `-I -B -X utf8`. Проведены локальные синтетические проверки, не приёмка на пользовательских данных.

Источники ожиданий: START, FIX-2.6.1 и старый API 49c286b59b4a3f83e5d5ecf0a1175af0bd4e6d7d. До чтения результатов и тестов исполнителей закреплены:

- `plan.json`: d5805fac31520c9e3ffb15bece0dd460274fab71a33b692fa8f9461f1d301328;
- `fixtures.py`: 0737f09fa8474614ebf006d45fba2745ce76c4b1f0d1423c7300077a6e2d68d6;
- `probe.py`: 955154d95f5d18367c9ea69e13e81a88cfe9ad7dd163796525794cb9b444d919.

Идентификатор списка снимка от ведущего: 9f779f8bceb933788b81108cdcda947ddd51d20b61ac74ab0f52fb95c452f01f. Проверенный wheel: 5539fba8b5bbac6286ae135e8c05146bdc2e19217b0bd7e6157be90d8a45af70, SHA-256 всех 48 установленных .py совпали с архивом. Это не независимая сборка wheel.

## Что изменилось

Воспроизведение одним и тем же скриптом на отдельных профилях. В таблице — прошедшие утверждения, не число независимых задач. Сначала выполнен кандидат; база проверена тем же неизменённым скриптом.

| Проверка | 2.6.0 | 2.6.1 | Наблюдаемый пример |
|---|---:|---:|---|
| F1 | 58/68 | 68/68 | `ParcelMeter.loadManifest`: чужое use, 8 альтернатив → r4, recheck/version_different, 0. Отсутствующий `DeckIndex.storeManifest`: use → insufficient. |
| F2 | 83/96 | 96/96 | `dock/berth.ts`, r5/quay: conditions_different → use/quay, 1 альтернатива. Запрос отозванного пути без других наблюдений этого пути: use → insufficient. |
| F3 | 100/105 | 105/105 | dispatch → seal → gauge: вместо obsolete, proof/past.txt rev.5 теперь probeA, proof/gauge.txt rev.3. Два контрпримера: contested без произвольного basis. |
| F4 | 138/211 | 211/211 | 16 схем × 12 утверждений, включая OpenAPI 3.0 и границы выше 2⁵³. При integer/null внутри (-4,-3) вместо empty_domain — required и nullable verified, число не подтверждается. |
| F5 | 34/48 | 48/48 | 17 и 18 модулей: вместо ready=true и остаточных БД/манифеста после accept теперь module_limit_exceeded (группа, число, лимит 16), отказ без записи. 15/16 и две группы по 16 с 15 общими модулями зарегистрированы. |
| Старый профиль и передача | 40/44 | 44/44 | Сохранена ранее измеренная nullable с enum при снятии enum и той же гарантии; прежний unavailable имеет другой отпечаток. |
| **Итого** | **453/572** | **572/572** | В 2.6.0 119 несоответствий ожидаемым утверждениям, не 119 независимых дефектов. |

У кандидата для 59 запросов совпали полные ответы поиска по умолчанию и full_scan, включая восстановление индекса. Четыре из этих запросов также сверены через настоящие CLI и MCP stdio. Проверены бюджет UTF-8, инвалидирование курсора страницы и дельты. Журнал и хеш БД при чтении не изменились. Вектор — тестовый дубль с постоянной близостью, не реальная ONNX-модель.

Передача: пакет 2.6.0 зарегистрировал ESM с 16 модулями, сохранил историю. На копии 2.6.1 нашёл задачу без ID по inbound.mjs. При A контроль валиден, после регистрации B и возврата A клиент всё ещё заблокирован; finish без нового измерения вернул ConflictError («unresolved conclusions: client») без нового события. После нового замера клиент принят, закрытие done, accepted_at_close=true. Audit, check_history(rev.3), исторический handoff и повторное чтение оригинала клиентом 2.6.0 без расхождений. Алгоритм continuum.openapi/1 не менялся.

Отдельно после основной серии: `upgrade.py`, 65/65, в том числе сверка wheel, пять дополнительных копий старых индексов F1–F3 (index_ready=true) до и после rebuild_index; исходные байты сохранены. Это регрессионная проверка, не прибавлена к первичной.

## Контроли и воспроизведение

`verify.py --stage after`: код 0, differences=[], skipped=[], OpenAPI 140/140 (110/30), контроль по файлу 40/140 (10/130). `test_261*.py` из снимка с установленным пакетом: код 0, 37 успешных из 38, один пропуск `test_261_scope.BranchLifetime.test_same_reflog_bytes_and_inode_do_not_merge_two_lifetimes` (Linux stat birth time). В B1 не запускались полный suite, Linux, внешние сервисы или рабочие профили.

Запускать из нейтрального каталога со скриптами и plan.json, для повторения заменить имена выходов на новые. Первая диагностическая попытка candidate01 с относительным --old-python завершилась WinError 2 после смены cwd (код 1, до тестов); повтор выполнен с абсолютным путём и без изменения скрипта. В Windows sys.orig_argv у venv может содержать системный launcher, фактическое окружение подтверждено путями site-packages и метаданными.

```powershell
$old = (Resolve-Path ..\env260\Scripts\python.exe).Path
$new = (Resolve-Path ..\installed-fix261\Scripts\python.exe).Path
$kit = 'C:\Users\User\Documents\ChatGPT\Continuum-Next\.work\Continuum-Next-2.6.1-2.7.0'
& $new -I -B -X utf8 probe.py --old-python $old --version 2.6.1 --out candidate02  # 0
& $old -I -B -X utf8 probe.py --old-python $old --version 2.6.0 --out base01      # 1: обнаружены расхождения
& $new -I -B -X utf8 "$kit\verify.py" --repo ..\installed-fix261\Lib\site-packages --stage after --out b1-review.json  # 0
& $new -I -B -X utf8 -m unittest discover -s ..\fix261\tests -p test_261*.py -v  # 0
& $new -I -B -X utf8 upgrade.py ..\run-fix261\continuum_next-2.6.1-py3-none-any.whl base01 upgrade01  # 0
```

Доказательства: `candidate02/report.json`, `base01/report.json`, `upgrade01/report.json`, `b1-review.json`, `tests01.stderr.txt`; отчёты содержат фактические ответы, команды, сравнения и коды дочерних процессов. Базы и окружения для повторения прикладывать не нужно.
