# Continuum transfer/2 · стенд исследования 3.0

Это не релиз 3.0 и не часть wheel. Используется публичный Store 2.3.1. [Результаты](../../artifacts/continuum3-v2/README.md) · [Участники](../../artifacts/continuum3-v2/participants.md) · [Ограничения механизма](CONTRACT.md) · [Пилот читателя и бюджет](../../artifacts/continuum3-v2/pilot.md).

## Пересчитать сданные результаты

Запуск из корня репозитория в PowerShell. Нужны исходные байты, включая LF. Проверено на Windows с CPython 3.13.9. Сеть и профиль пользователя не нужны. Для `preflight` и теста сериализации нужен `httpx==0.28.1`. Для доказательства неизменности применяйте **audit**, не `run`. При ненулевом коде выхода остановиться, проверить файлы и версию. Не обновлять хеши поверх старого прогона.

```powershell
$a = 'artifacts/continuum3-v2'
python -B -X utf8 -m unittest discover -s experiments/continuum3_v2 -t . -v
python -B -X utf8 -m experiments.continuum3_v2.contest audit "$a/open"
python -B -X utf8 -m experiments.continuum3_v2.contest audit "$a/selection"
python -B -X utf8 -m experiments.continuum3_v2.composition audit "$a/composition"
python -B -X utf8 -m experiments.continuum3_v2.organization audit "$a/organization"
python -B -X utf8 -m experiments.continuum3_v2.reader preflight "$a/reader"
python -B -X utf8 -m experiments.continuum3_v2.reader audit "$a/reader"
python -B -X utf8 -m experiments.continuum3_v2.reader_continue audit
python -I -S -B -X utf8 "$a/checks/reader_review.py"
python -I -S -B -X utf8 "$a/checks/reader_filter.py"
python -I -B -X utf8 "$a/checks/reader_incident.py"
python -B -X utf8 -m experiments.continuum3_v2.bindings audit "$a/bindings"
python -B -X utf8 -m experiments.continuum3_v2.diagnostics audit $a
python -B -X utf8 -m experiments.continuum3_v2.contest audit "$a/final"
python -B -X utf8 -m experiments.continuum3_v2.decision audit $a
```

Последняя команда — окончательный допуск. Первичный `contest` сохранён побайтно: он не учитывал `fixed.recovery_stale` в автоматическом исключении. По замечанию V2 [decision.py](decision.py) дополнительно исключает применение устаревшего основания в любой из четырёх ячеек: изменённая и восстановленная ветви, свои и общие публикации. До открытия контроля сделана проба с ненулевой ячейкой на открытом примере и заново проверены отбор и комбинация по исходным записям. Приём ответов, разбиения, оценки и критерий «ноль применений» не менялись. Не используйте одно поле `contest.best` вместо окончательного решения.

### Закрытый пилот читателя

Платные запросы завершены. **Не выполнять повторно.** [План, поправка и результаты](../../artifacts/continuum3-v2/pilot.md). Сохранили исходные модули и журналы без изменений. `reader audit` без флага проверяет 36 программных ответов. Исходный `reader audit … --live` намеренно останавливается после первого пропуска; `reader status … --live` не видит отдельное продолжение. [reader_continue](reader_continue.py) проверяет хеши исходного журнала, двух чтений метаданных, кода и порядка слотов. Его `status` и `audit` учитывают оба журнала. `failed=[0]`, `unknown_usage=[0]`, `pending=[]`, `recorded=35` — окончательное состояние. Аудит проверяет целостность, не доказывает списание или правильность ответов. Пересчёт `reader_review.py` не использует клиент и штатный оценщик. Для `reader_incident.py` нужен HTTPX, подключение к сети подменено имитациями.

Однократные операции координатора (история, не инструкция по повтору): модуль `reader`, команда `run artifacts/continuum3-v2/reader --live --approve 4127e779…`; `reader_access probe --approve 084ce978…`; отдельное согласование и проверка метаданных проекта [787fee28…](../../artifacts/continuum3-v2/reader/continuation/project-access.reserve); `reader_continue run --live --approve da2dad8a…`. Полные отпечатки — в журналах. Для последнего запуска использованы `python-dotenv==1.2.2` без интерполяции и `httpx==0.28.1`. [Транспорт](reader_transport.py) принимает только проектный ключ в процессе пилота. Ключ не нужен для чтения журналов. [Проверки доступа](test_reader_access.py) и [продолжения](test_reader_continue.py) работают на копиях с имитацией транспорта.

Для [проверки формулировки](bindings.py) выполнены только `prepare` и `audit` с 24 сериализациями HTTPX и программными контролями. Ключ не нужен, режима отправки нет. Это отдельные синтетические данные для следующего опыта.

### Что проверяется

1. [Генератор](worlds.py) создаёт источники с версией и средой, переставляет домены, значения полей, флаги исключений, операции, идентификаторы, допустимые пробы и варианты ответа. Два совместимых объяснения первоначальных точек, два возможных действия по измерению, только одно различает объяснения. На открытом примере заказа проверяются формат `quantity` и округление: старый ответ `[14, 2800]`, при смене формата `RECHECK` с сохранением округления, после восстановления `["14", 2800]`. Семейство отгрузки сочетает комплектование и маршрут. На переносе меняются документ, соответствие полей и зависимость: сбор за единицу либо тариф маршрута. В открытом экспорте оставлено одно правило, в конкурсном переносе — все опубликованные; чувствительность к удалению одного проверена V2.
2. [Цикл](cycle.py) ограничивает автора действиями `choose` и `publish`. Нельзя запрашивать произвольные измерения. В [журнале](journal.py) до пробы фиксируются привязка, лимит, гипотеза, прогноз автора и вычисление из формулы. До калибровки фиксируются отдельное предложение и оба прогноза для неё. Неоднозначное объяснение не публикуется даже при верном прогнозе. Опровержение первой гипотезы не запрещает её уточнить **на пробе**, но после калибровки подгонки нет. Это детерминированные приборы, не реальные клиенты. Независимость калибровки означает другой заранее заданный вход и отдельное измерение, а не случайный шум или гарантированное различение альтернатив.
3. Реальные `create_task / claim_task / checkpoint_task / finish_task / publish_rule` в отдельной временной БД. Новый Store получает первичные записи через `handoff`, действующие правила через `project_rules` с проверкой `context(for_use=True)`. Проверяется совпадение источников, всех ID, проекции и опубликованного текста; неверная выдача останавливает прогон. Неизменённая копия, `impact` соседа и обязательного входа делаются из общего снимка через публичный backup. Восстановление — другое исследование и новая редакция, а не отмена отзыва по умолчанию. Сохраняются события ветвей и общий префикс, квитанции и контрольные суммы. Временная SQLite после опыта не требуется.
4. [Передача](protocol.py) сравнивает A — вопрос; B — все первичные измерения; C — B и все действующие правила; D — B и обратимая текстовая записка; E — B и только последнее правило, если оно принято. Записка кодируется и декодируется адаптером до вызова программного читателя, времена измерены отдельно. В C и E одинаковы байты истории, вопрос, позднее правило, порядок и лимиты. Длина пакета закономерно различается. При отсутствии раннего правила в собственной траектории C=E; такие миры не отбрасываются.
5. [Сравнение](trial.py) раздельно оценивает `fixed` на одинаковых публикациях программного исследователя и `own` на самостоятельно собранной истории. До начала, после первого и после обоих эпизодов — одно и то же задание. На каждом чтении — новая сессия без частного состояния. При лимите 1 либо 0 считаются повторные выводы `public.candidates`, а не чтения строк или новые измерения. [Оценщик](score.py) отделяет угаданный ID от пары с точными типами, всех ссылок и достижения цели. При двух неполных основаниях можно запросить любое недостающее, но для успеха после изменения требуется именно затронутый источник **и** сохранение оставшегося. Одной оценки ответа недостаточно для проверки целостности истории: обязательно аудировать также журнал.
6. [Исполнитель](executor.py) запускает [worker](worker.py) из временного каталога в изолированном режиме Python. Передаются только JSON-аргументы, `public.py` и участник. Есть проверка импортов, лимиты и проверка неизменности входа. Это не системная песочница. Считаются вызовы, байты, повторные выводы, вычисления `public.evaluate`, строки Python, время и дополнительный пик Python-аллокаций метода, не RSS процесса. [Стоимость пути](metrics.py) — три выбора, три публикации и три чтения (C, смена, восстановление); в числе измерений также по две начальные точки на исследование. Производные чтения A–E и проверки отдельно, не новые наблюдения. Медиана цикла включает работу журнала; полное время опыта содержит также служебные действия. Время под трассировкой не является производительностью продукта.

## Повторить открытый прогон с остановкой

Используйте **новую** директорию на локальной файловой системе, поддерживающей жёсткие ссылки. Одна завершённая запись публикуется без перезаписи; незавершённый конкурс продолжают с первой недостающей записи. Проверки хешей обнаруживают случайную порчу или дрейф, но не заменяют внешнего доверенного якоря. Отличия UUID, часов, порядка независимых событий и пиков памяти между двумя повторами допустимы только при совпадении соответствующих проекций и решений. Сравнение выходов — `signature`, не байты разных SQLite.

```powershell
$d = Join-Path $env:TEMP ("transfer-" + [guid]::NewGuid())
python -B -X utf8 -m experiments.continuum3_v2.open_examples
python -B -X utf8 -m experiments.continuum3_v2.contest prepare $d --split open --salt diagnostic
python -B -X utf8 -m experiments.continuum3_v2.contest run $d --stop-after 1
python -B -X utf8 -m experiments.continuum3_v2.contest audit $d  # ожидается ошибка: не все миры
python -B -X utf8 -m experiments.continuum3_v2.contest resume $d
python -B -X utf8 -m experiments.continuum3_v2.contest audit $d
```

### Воспроизвести отбор и другие серии в новом месте

Выполненные независимые команды и сравнение: [V1](../../artifacts/continuum3-v2/checks/V1/report.md), [V1 для m52](../../artifacts/continuum3-v2/checks/V1/supplement.md), [V2](../../artifacts/continuum3-v2/checks/V2/report.md). Следующий блок — порядок воспроизведения из репозитория. Соли уже открытых наборов берутся из соответствующих планов. Первичная подготовка использовала их заранее зафиксированные значения. Формируются новые квитанции, поэтому хеш нового плана чтения не даёт разрешения на живой запуск.

```powershell
$a = 'artifacts/continuum3-v2'
$r = Join-Path $env:TEMP ("replay-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $r
$s = (Get-Content -Raw -Encoding utf8 "$a/selection/plan.json" | ConvertFrom-Json).salt
python -B -X utf8 -m experiments.continuum3_v2.contest prepare "$r/selection" --split selection --salt $s --candidates m31 m74 m91 m92
python -B -X utf8 -m experiments.continuum3_v2.contest run "$r/selection"
python -B -X utf8 -m experiments.continuum3_v2.contest audit "$r/selection"
python -B -X utf8 -m experiments.continuum3_v2.composition run "$r/composition"
python -B -X utf8 -m experiments.continuum3_v2.composition audit "$r/composition"
$s = (Get-Content -Raw -Encoding utf8 "$a/organization/plan.json" | ConvertFrom-Json).salt
python -B -X utf8 -m experiments.continuum3_v2.organization run "$r/organization" --salt $s
python -B -X utf8 -m experiments.continuum3_v2.organization audit "$r/organization"
$s = (Get-Content -Raw -Encoding utf8 "$a/reader/plan.json" | ConvertFrom-Json).salt
python -B -X utf8 -m experiments.continuum3_v2.reader prepare "$r/reader" --salt $s
python -B -X utf8 -m experiments.continuum3_v2.reader run "$r/reader" --stop-after 5
python -B -X utf8 -m experiments.continuum3_v2.reader audit "$r/reader"  # ожидается отказ
python -B -X utf8 -m experiments.continuum3_v2.reader resume "$r/reader"
python -B -X utf8 -m experiments.continuum3_v2.reader audit "$r/reader"
python -B -X utf8 -m experiments.continuum3_v2.diagnostics run $r
python -B -X utf8 -m experiments.continuum3_v2.diagnostics audit $r
```

В [проверке организации](organization.py) один результат первого эпизода переиспользуется через копии журнала; в каждой ветви такой же автор, выбор, публикация, проба, калибровка и одинаковый свежий читатель. Дополнительная ветвь контроля получает частную запись при том же сбросе. Специализация авторов не проверялась. Программные прогнозы отдельно сопоставлены при одинаковой формуле и замерах. В [диагностике](diagnostics.py) заморожены отрицательные контроли, чтение B с лимитом после смены и сравнения на одинаковой пробе. Дополнительные открытые контрпримеры — [test_identifiability.py](test_identifiability.py).

Координатор выполнил один раз: `decision freeze $a` → `decision prepare $a --salt <заранее зафиксированная соль>` → `contest run "$a/final"` → `contest audit "$a/final"` → `decision conclude $a` (модули с тем же префиксом `python -B -X utf8 -m experiments.continuum3_v2.`). Сейчас финальные данные открыты, для нового исследования не являются закрытыми. Не запускать повторный отбор по ним. Для v1 нужен строго отдельный снимок [6eecc50](../../docs/acceptance-231.md); прежние вызовы не возобновлять.
