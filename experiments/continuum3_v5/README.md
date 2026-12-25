# Continuum Transfer5 · лаборатория, не версия продукта

[Выводы и границы](../../artifacts/continuum3-v5/REPORT.md) ·
[Незавершённое и продолжение](../../artifacts/continuum3-v5/RESUME.md).
Этот каталог не входит в wheel 2.7.2. Нет установки в рабочий профиль, общей базы
или автоматического перехода на 3.0. Обращения к внешним моделям не являются частью тестов.

## Автономный пересчёт

Выполнять из корня исследовательской поставки или checkout. Нужен CPython ≥3.11,
для побайтного восстановления — 3.13.9; версии пакетов Windows зафиксированы в
[freeze.out](../../artifacts/continuum3-v5/checks/environment/freeze.out).
На Linux исходная подготовка III и серия V шли в Python 3.13.18, SQLite 3.40.1.
Для `verify` достаточно стандартной библиотеки. Для расчёта чисел нужны NumPy,
jsonschema с зависимостями и доступная для импорта принятая 2.7.2. Пересчёт VI
загружает модуль памяти даже при чтении готовых результатов. Оригинальные версии:
numpy 2.5.5, jsonschema 4.26.0. Для Linux x86-64 есть отдельная [опись колёс](../../artifacts/continuum3-v5/checks/environment/linux-wheels.json).
Чтение квитанций не требует ни ключа, ни базы HTTP, ни интернет-соединения.

~~~powershell
$lab = 'experiments.continuum3_v5'
$a = 'artifacts/continuum3-v5'
python -B -X utf8 -m "$lab.publication" verify
python -B -X utf8 -m "$lab.publication.pause"
~~~

После обоих патчей продукт уже доступен из корня. В отдельной распакованной
исследовательской поставке откройте одноразовую оболочку и перед следующими
командами укажите в ней путь к wheel из соседнего распакованного архива.
В саму систему ничего устанавливать не требуется.

~~~powershell
$wheel = '../continuum-next-2.7.2/artifacts/cn-272/accepted/wheel/continuum_next-2.7.2-py3-none-any.whl'
if ((Get-FileHash -LiteralPath $wheel).Hash -ne '59b05fc3922d02ac58be38e0426da4c409baf29576ddc74dda4a97926eafbeb3') { throw 'Не та сборка' }
$env:PYTHONPATH = (Resolve-Path -LiteralPath $wheel).Path
~~~

~~~powershell
python -B -X utf8 -m "$lab.publication" recount
python -B -X utf8 -m "$lab.publication.pilot"
python -B -X utf8 -m "$lab.publication" deep
~~~

`verify` проверяет состав, контрольные суммы, версии построителей и связь с
предрегистрацией. Единственное скрытое поле в публичной копии — пометка
владельца об остатке на счёте. `--original-prereg <путь>` дополнительно проверяет
непубличный оригинал, если он имеется, не печатая его содержание.
`publication.pause` сверяет последний момент отправки и закрытые очереди по
публичным квитанциям; `--workspace <путь>` дополнительно проверяет местные
БД только для чтения. Это не команда запуска модели или снятия запрета.
К базовому журналу из 12 826 ответов добавлен 361 ответ VI, включая
180 шагов до перерыва. Итог `usage` уже включает `usage_at_first_pause`.
Подробные результаты находятся в `VI.estimates`. Остановка r3 и все
назначенные первые сдачи проверяются раздельно. Другая реализация пересчёта
по анонимизированным проекциям:

~~~powershell
$D = 'artifacts/continuum3-v5'
python -I -S -B -X utf8 "$D/continuation/VI/reviews/replay/check_prefix.py" $D
if ($LASTEXITCODE) { throw 'Префикс r3' }
python -I -S -B -X utf8 "$D/continuation/VI/reviews/final-replay/script.py" $D
if ($LASTEXITCODE) { throw 'Пересчёт VI' }
python -I -S -B -X utf8 "$D/continuation/VI/reviews/final-critique/script.py" $D
if ($LASTEXITCODE) { throw 'Контрпримеры VI' }
~~~

Для двух последних команд эталоны — `expected.json` рядом с каждым скриптом.
Сравнивайте разобранный JSON. Первая команда относится только к префиксу r3,
её расчёт **не надо прибавлять** к финальному. Все три используют стандартную
библиотеку. В итогах `publication recount` поле `VI.trace_differences` связывает
порядок истории, вызовы и результат инструмента по дополнительным хешам.
[Что именно проверяется](../../artifacts/continuum3-v5/continuation/VI/RESULTS.md).

`recount` дополнительно пересчитывает цену каждой отправки,
сопоставляет вызовы с заданиями и опытами, повторяет оценку VI по допущенным
проекциям, десять типов показателей **только там, где есть наблюдения**, и
описательные сравнения. `pilot` строит таблицы открытой III из сохранённых проб,
проверяет правильность по сертификатам и заново выполняет локальные измерения.
`deep` проверяет также все строки II, разворачивает назначения III и квитанции IV,
сверяет дополнительные срезы. Подготовленные назначения не являются ответами.
Для проверки подлинности самих исходных ответов и скрытых тестов нужен отдельный
доступ к хранилищу координатора. Хеши здесь не являются внешними подписями.

Для [независимого пересчёта](replay/README.md) достаточно NumPy и восстановленных
ниже I, II и IV. После регенерации выполните
`python -B -X utf8 -m "$lab.replay" --raw "$tmpLab" --output "$tmpLab/independent"`.
Он строит свои панели из первичных проекций первого среза, не импортируя
исходные агрегаторы. Для дополнения VI предусмотрены команды выше.
Отдельно доступны [различающие случаи и проверки причин](../../artifacts/continuum3-v5/roles/counterexamples/REPORT.md).

### Первичные данные

* I: `assignments/I`, `runs/I`, `tables/I`; в raw.jsonl.gz одна строка на сценарий
  с траекториями всех ветвей. Порядок полей — [описание](applicability/README.md).
* II: `assignments/II/trials.jsonl.xz` × список в arms.json. Распакованные по порядку
  `runs/II/events-*.jsonl.xz` в сумме дают исходный events.jsonl. Ключ — trial и arm.
  Идентичность постановки восстанавливается из семени и видимых данных; исходные
  закрытые деревья судьи не нужны для пересчёта долей. Различимость отдельно в
  witnesses.jsonl.xz. Технический блок обработки не единица статистики.
* III: `runs/api` хранит один физический dispatch на строку roster и одну подтверждённую
  квитанцию на строку calls. SHA-256 исходных идентификаторов вместо самих ID.
  В `checks/III` есть ровно один раз учтённый выбранный TXT из настройки и
  сравниваемые назначения check. Сводка summary.json содержит исходные отпечатки:
  замена response_id и перепаковка описаны в publication.json. Состав финала
  `assignments/III`: каждая запись содержит блок, проект, случай и две перестановки
  18 колонок. Порядок и полные ID всех назначений проверяются без HTTP.
* IV: сигналы, сертификаты и расписание в `assignments/IV`, первые выборы и траектории
  в `runs/IV`, различия и матрица в `tables/IV`. В compact.zip только у повторяемых
  идентификаторов замера и ссылки на него убрана избыточность. При восстановлении
  проверяются независимые от упаковки SHA всех исходных строк каждого проекта.
* V: заранее назначенный поток и порядок в `assignments/V`, времена, ответы, фазы
  и восстановление в `runs/V`. Таблицы и график в `tables/V`; пилоты и отдельная
  длинная калибровка в `checks/V`. Значения часов нельзя заново получить из кода.
* VI: `checks/VI/{dev,check,refusal}` раздельны. Происхождение — в corpus, испытания
  приёмщика — в independent, реестр отложенных задач — в `assignments/VI`.
  [Продолжение VI](../../artifacts/continuum3-v5/continuation/VI/RESULTS.md)
  связывает вызовы, первые сдачи, результаты и расходы с исходными назначениями.
  Исходники и тесты реальных проектов в поставку не входят.
* Сквозная передача: `journey/model/*.proof.json` и сессии в `score.json` связываются
  с `runs/api/calls.jsonl.gz` по assignment_id, телу, профилю и фазе. Поле
  `receipt_sha256` в старшей схеме journey — это `response_sha256` в общем журнале,
  а не одноимённый хеш транспортной обёртки.

Распаковка и восстановление не заменяют исходные файлы. Указать пустой рабочий каталог:

~~~powershell
$tmpLab = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid()))).FullName
python -B -X utf8 -m "$lab.publication.roster" "$a/assignments/III" --output "$tmpLab/roster.jsonl"
python -B -X utf8 -m "$lab.publication.routes" restore "$a/runs/IV/compact.zip" "$a/runs/IV/runs.sha256.json" "$tmpLab/runs.zip"
foreach ($s in "I","II","IV") {
    python -B -X utf8 -m "$lab.publication.recreate" $s "$tmpLab/$s.jsonl"
}
python -B -X utf8 -m "$lab.publication.recreate" III "$tmpLab/b0000.jsonl" --block 0
~~~

Для пересборки прикладных ветвей использовать принятую 2.7.2 в одноразовой среде.
Например, из чистой копии с обоими патчами дополнить **первый** запуск команды
III параметрами `--project "$tmpLab/b0000" --workers 2`. Это заново проверяет
сравнение FULL/SQL, истину, выбор формы, приборы и тела 5 976 назначений на блок.
Не отправляет задания, не предполагает одинаковых часов. Номера блоков 0–296.

### Стенд и проверки

Полный набор тестов включает запуск дочерних Python и локального Node.js.
На Windows нужен настоящий python.exe, не промежуточный процесс venv при проверке PID.
Использовать проверенные пакеты в изолированном окружении, не добавлять ключи.
При наличии исходников продукта в корне они должны соответствовать принятому wheel.
При работе только с исследовательским архивом распаковать принятый wheel в локальный
каталог и добавить его в PYTHONPATH **только тестового процесса**. Для установки
зависимостей без сети использовать имеющийся локальный wheelhouse, а не рабочий профиль.

~~~powershell
python -B -X utf8 -m unittest discover -v -s experiments/continuum3_v5 -t .
python -B -X utf8 -m "$lab.development" replay "$a/checks/VI/check"
python -B -X utf8 -m "$lab.adviser.test_cases"
~~~

Более узкие команды: [генератор](worlds/README.md), [проверяющий](oracle/README.md),
[анализ](stats/README.md), [I](applicability/README.md),
[II](false_evidence/README.md), [III](model_eval/README.md), [IV](routing/README.md),
[V](architecture/README.md), [VI](development/README.md), [корпус](corpus/README.md),
[JS-судья](js_eval/README.md), [FULL](memory/README.md), [SQL](sql/README.md),
[передача](journey/README.md), [транспорт](transport/README.md),
[советник OFF](adviser/README.md). Описания отдельных ролей могут показывать
пути из их независимых рабочих копий. Сеть не нужна для повторного расчёта;
`live`, `resume`, `retry` не шаги этого процесса.
