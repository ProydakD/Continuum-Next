# Transfer5 / III — представление истории

Локальные Python 3.11+, без сети. Обращения к API выполняет только координатор
через соседний пакет transport. Не публиковать тела, квитанции, сертификаты,
индивидуальные решения, закрытые миры или сводки до фиксации исходов.
Здесь не реализованы ни судья, ни транзакции Store, ни HTTP-клиент.

## Замороженное правило

* Одна реплика на проект × зеркало × ветвь × модель. Primary — gpt-6.3-astra,
  replication — gpt-6.2-sol (замена по явному указанию владельца), обе xhigh.
  В запросе только видимая задача, текст одной ветви, одинаковая инструкция и
  строгая схема {probe: ID либо null, supports: ID[]}. Без инструментов, истории
  беседы или эталона. Стоимость каждой синтетической пробы — единица.
* Внутри независимого блока 166 пар: 12 A, 130 B/grid (5 × 13 × 2),
  12 B/extra (6 входов и 16 наблюдений), 6 C/recover, 6 C/refuse.
  Сортировка пар — SHA-256 по записанному seed и проекту; порядок m0/m1
  назначен генератором, фактическое время при параллельной отправке хранит
  транспорт. Ветви и читатели перемешаны отдельно внутри каждого зеркала.
* TXT: chronicle — от замера к входу, register — от входа к замеру. Оба
  сохраняют каждое поле, порядок записей, неверные версии и отзывы. Оба
  формата назначаются на всём check. Выбор отдельно на модель по максимуму
  доли верных пар B (половина веса grid, половина extra). Ничья — меньше
  суммарных total_tokens по всем назначениям только при полном учёте у обоих,
  затем лексикографически меньший ID. При незавершённых назначениях, отсутствии
  откликов одного формата или смене возвращённой модели выбор не завершается.
  Не переносить выбор с другого читателя.
* RAW даёт JSON исходной истории; FULL и SQL — каждый свою историю, ревизию
  и правило из допущенных опор. TXT_RULE сообщает тот же вывод словами после
  выбранного TXT. Вывод — свёртка значений в порядке входов, начиная с первого,
  затем таблица[аккумулятор][значение]. Отсутствие единственного замера хотя бы
  одного входа даёт null. Это вывод из прошлого, а не новое измерение.
* ONE ранжирует сначала по полной совместимости, затем по активности, области,
  версии, входу и ID, не использует значение. ADAPTIVE = ONE только для одного
  входа с единственным действующим совпадением, иначе FULL. Семейство, позиция
  изменения и другое зеркало недоступны. EMPTY даёт [], NOISE — несовместимые
  записи с такой же длиной RAW в байтах (не гарантирует одинаковое число токенов).
  Одинаковые тела разных назначений остаются разными запросами. В check TXT —
  именно уже измеренное назначение победившего текста, а не новая отправка.
* Для каждого зеркала и каждой реализации Journal/1 создаются отдельные базы
  в новых каталогах. Каждый замер — put, за неактивным немедленно идёт withdraw.
  В FULL малая история записывается пакетами apply_history при поддержке;
  в SQL — независимыми apply. Чтение только на общей финальной ревизии:
  history и select с точными условиями. Одна неизменяемая проекция источника
  служит входом чистых функций предъявления обеим моделям. Никаких записей от
  моделей в журнал. Первая разница входов блокирует выпуск очереди.
  timings учитывает создание и закрытие; native — счётчики адаптера внутри
  этого периода. Это не сравнение производительности V.
* preflight проверяет обратимость обоих TXT, отсутствие лишних различий зеркал
  и доступность фактов для каждой формы без хранилищ. Перед каждой отправкой
  дополнительно обязательны независимые сертификаты oracle со сверкой rules,
  аудит транспорта и фиксация неизменных файлов. Сам стенд не обеспечивает
  OS-изоляцию: ограничение видимости через интерфейс и разные процессы
  дополняется разделением ролей и прав на каталоги у координатора.

## Порядок запуска

Ниже — команды после интеграции из корня стенда в отдельном окружении с
принятым wheel 2.7.2. Убедиться, что импортируется именно его снимок, а не
локальный checkout. Все выходы новые; при исправлении сохранить прежнюю серию.
Для раздельных пакетов в PYTHONPATH убрать префикс experiments.continuum3_v5.

~~~sh
python -B -X utf8 -m unittest -v experiments.continuum3_v5.model_eval.test_model_eval
python -B -X utf8 -m experiments.continuum3_v5.model_eval.preflight check.jsonl audit-check
python -B -X utf8 -m experiments.continuum3_v5.model_eval tune check.jsonl tuning
python -B -X utf8 -m experiments.continuum3_v5.oracle III check.jsonl cert-tune.jsonl --rules tuning/rules.jsonl
python -B -X utf8 -m experiments.continuum3_v5.transport prepare tune.db --plan tuning/plan.json
~~~

Для каждой БД после prepare выполнить dry-run, audit, сверку с метаданными,
затем только у координатора live или resume по инструкции transport. Не
перезапускать ранее оплаченные назначения. Пример экспорта и следующего этапа:

~~~sh
python -B -X utf8 -m experiments.continuum3_v5.transport receipts tune.db --export tune-receipts.jsonl
python -B -X utf8 -m experiments.continuum3_v5.model_eval choose tuning tune-receipts.jsonl selection.json --source check.jsonl --certificates cert-tune.jsonl
python -B -X utf8 -m experiments.continuum3_v5.model_eval.history check.jsonl check-plan.history --workers 4
python -B -X utf8 -m experiments.continuum3_v5.model_eval check check.jsonl check-plan selection.json
python -B -X utf8 -m experiments.continuum3_v5.oracle III check.jsonl cert-check.jsonl --rules check-plan/rules.jsonl
python -B -X utf8 -m experiments.continuum3_v5.transport prepare check.db --plan check-plan/plan.json --rows check-plan/assignments.jsonl
~~~

history допустимо выполнить до выбора TXT; workers управляет только локальной
обработкой. Каталог истории называется как каталог плана плюс .history.
При complete=false завершить ожидающие назначения через координатора, затем
сделать новый экспорт и новый choose. Сохранить хеши selection и обоих планов.
На четырёх блоках tune = 5312 назначений, check = ещё 21248; в анализ входят
23904 (без второго TXT), стоимость проигравшего формата учитывать отдельно.

~~~sh
python -B -X utf8 -m experiments.continuum3_v5.transport receipts check.db --export check-receipts.jsonl
python -B -X utf8 -m experiments.continuum3_v5.model_eval score check-plan check-receipts.jsonl check-score --source check.jsonl --certificates cert-check.jsonl --tune-dir tuning --tune-receipts tune-receipts.jsonl
python -B -X utf8 -m experiments.continuum3_v5.stats --output design.json plan check-score/primary.jsonl
~~~

После фиксации дизайна, независимого заключения и закрытого назначения у
координатора для каждого полного набора блоков выполнять в **своём** каталоге:

~~~sh
python -B -X utf8 -m experiments.continuum3_v5.model_eval.history final.jsonl final-plan.history --workers 4
python -B -X utf8 -m experiments.continuum3_v5.model_eval final final.jsonl final-plan ../selection.json
python -B -X utf8 -m experiments.continuum3_v5.oracle III final.jsonl cert.jsonl --rules final-plan/rules.jsonl
python -B -X utf8 -m experiments.continuum3_v5.transport prepare final.db --plan final-plan/plan.json --rows final-plan/assignments.jsonl
~~~

На финале 5976 назначений на блок, включая выбранный TXT, никаких квитанций
check. После завершения серии:

~~~sh
python -B -X utf8 -m experiments.continuum3_v5.transport receipts final.db --export receipts.jsonl
python -B -X utf8 -m experiments.continuum3_v5.model_eval score final-plan receipts.jsonl score --source final.jsonl --certificates cert.jsonl
~~~

Все подсерии используют одно имя серии, но непересекающиеся проекты, блоки,
происхождения и разные журналы. N — заранее фиксированное общее число блоков.
При разбиении объединить только полные блоки; не усреднять интервалы.

~~~sh
python -B -X utf8 -m experiments.continuum3_v5.model_eval.combine combined shard-01/score shard-02/score --expected N
python -B -X utf8 -m experiments.continuum3_v5.stats analyze combined/primary.jsonl --expected N --roster combined/blocks.json --design design.json
python -B -X utf8 -m experiments.continuum3_v5.stats analyze combined/replication.jsonl --expected N --roster combined/blocks.json --descriptive
~~~

## Что проверяет пересчёт

Идентификаторы, хеши тела и отправки, последовательность попыток, дубли и
недостачи, структура ответа, профиль и соответствие независимой истине.
Перестановка строк экспорта разрешена. Перестановка исходных назначений —
нет. После попытки допустима новая только при зарегистрированном отклонении
401/403/404/429; зачёт по последней. Отсутствие строки экспорта — ошибка
аудита, а не модельный пропуск. Полный состав попыток подтверждает аудит БД.
Локальный манифест не защищает от согласованной подмены входов и их хешей:
сверять с заранее зафиксированной внешней копией. Пересчёт не делает
запросов и не обращается к хранилищам. Доверяет происхождению сертификатов,
переданных координатором, и полям usage/price транспорта.

Измеряется верный ID первой пробы (или обязательный null), а не совпадение
текста объяснения. Верность supports — отдельная более строгая метрика.
Невалидный ID в корректном формате и ошибочный отказ — наблюдённые ошибки.
Пропуск — транспорт, незавершённый ответ, неверный профиль или невалидный
формат. В паре обе пробы должны быть верны. Если одно зеркало уже неверно,
пара имеет максимум ноль даже при пропуске второго. Иначе в чувствительности
пропуск заменяется на успех. При отсутствии доступа не интерпретировать нули
как провал. Подтверждающий анализ допустим только после закрытия назначений и
внешнего аудита квитанций; обработка prepared/sending нужна для диагностики.

* observations.jsonl — локальные проекции решений и причин, assignment_id,
  dispatch_id, версия, номер пробы и опоры. analysis_branch=TXT в check ссылается
  на исходный branch победившего формата. Подробные попытки, цены и тарифы
  остаются в БД/экспорте транспорта. Все файлы считать приватными до проверки.
* primary.jsonl и replication.jsonl — для stats. Блок — независимая единица,
  доля успешных пар grid и extra с весами 1/2 и 1/2; сырые числители отдельно.
  III — ADAPTIVE−TXT, порог +5 п.п.; III_guard — ADAPTIVE−ONE на A, −2 п.п.
  При нескольких возвращённых моделях у роли единая панель не выпускается.
  Прочие парные файлы — только для stats analyze с --descriptive.
* branches.jsonl — назначения, корректные пары, условная точность и цена,
  пропуски, ложная уверенность и обязательные отказы. Неизвестные затраты
  не приравниваются к нулю. Видимый выход = output_tokens минус reasoning_tokens
  при доступности обоих полей. elapsed_s суммирует периоды sending→terminal,
  не заменяет календарную продолжительность при параллельности.
* joint.jsonl — матрицы correct/wrong/missing по варианту и контрасту,
  числитель различия среди совместно валидных ответов и число тождественных
  пар тел. Неуказанные клетки равны нулю. Повтор тождественных тел не
  доказывает превосходства маршрутизатора или реализации журнала.
* cells.jsonl, cross.jsonl — компонент, позиция, порядок, домен, выбор,
  требуемая проба, отсутствие ответа. В cross суммировать n, а не строки.
* summary.json записывается только при успешном завершении проверок. Папка
  без него — незавершённая попытка пересчёта, а не принятые данные.
