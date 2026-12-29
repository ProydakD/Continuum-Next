# SQLFluff: примеры по публичным обращениям

17 обращений, 22 примера: 17 на разбор и 5 на отдельное правило (4 без замечания, 1 с замечанием). Пустых наборов нет. Для всех 17 обращений 28 декабря 2026 года через веб-инструмент были доступны исходная постановка и пример SQL либо описание нужной конструкции. Дата открытия на GitHub указана в начале `basis`; `accessed_utc` — время просмотра, а не публикации.

Примеры составлены заново с нейтральными именами. Учитывалась исходная постановка, без комментариев и исправлений. В `public.jsonl` поле `url` ведёт к ней, а `references` — к дополнительной документации. Справочники могут относиться к более поздним версиям, чем обращения. Версии ниже указаны по сообщениям, не по локальному окружению.

| Обращение | Диалект проверки | SQLFluff в сообщении |
| --- | --- | --- |
| [#2934](https://github.com/sqlfluff/sqlfluff/issues/2934) | snowflake | 0.11.2 |
| [#5443](https://github.com/sqlfluff/sqlfluff/issues/5443) | mysql | 2.3.5 |
| [#2904](https://github.com/sqlfluff/sqlfluff/issues/2904) | postgres | 0.11.1 |
| [#2820](https://github.com/sqlfluff/sqlfluff/issues/2820) | mysql | 0.11.0 |
| [#1836](https://github.com/sqlfluff/sqlfluff/issues/1836) | postgres | 0.7.1 |
| [#1936](https://github.com/sqlfluff/sqlfluff/issues/1936) | sparksql | 0.8.2 |
| [#3429](https://github.com/sqlfluff/sqlfluff/issues/3429) | redshift | 0.13.2 |
| [#3091](https://github.com/sqlfluff/sqlfluff/issues/3091) | ansi | 0.12.0 (веб) |
| [#4510](https://github.com/sqlfluff/sqlfluff/issues/4510) | bigquery | 1.4.5 |
| [#895](https://github.com/sqlfluff/sqlfluff/issues/895) | bigquery | 0.4.1 |
| [#4460](https://github.com/sqlfluff/sqlfluff/issues/4460) | teradata | 2.0.0a5 |
| [#3053](https://github.com/sqlfluff/sqlfluff/issues/3053) | postgres | 0.12.0 |
| [#3365](https://github.com/sqlfluff/sqlfluff/issues/3365) | postgres | 0.13.1 |
| [#4897](https://github.com/sqlfluff/sqlfluff/issues/4897) | mysql | 2.1.1 |
| [#3243](https://github.com/sqlfluff/sqlfluff/issues/3243) | tsql | main (без SHA) |
| [#5058](https://github.com/sqlfluff/sqlfluff/issues/5058) | oracle | не указана |
| [#1911](https://github.com/sqlfluff/sqlfluff/issues/1911) | ansi | 0.8.1 |

## Что проверяется

- `parse` — локальный разбор без ошибки и с точным сохранением исходной строки. Наличие таблиц, ключей и других объектов не проверяется.
- `clean` и `warning` — соответственно отсутствие или наличие замечания только заданного правила. В [#3091](https://github.com/sqlfluff/sqlfluff/issues/3091) для L003 с `indented_using_on=true` взят предложенный в обращении отступ, а не универсальная норма SQL. Для [#3053](https://github.com/sqlfluff/sqlfluff/issues/3053) и [#3243](https://github.com/sqlfluff/sqlfluff/issues/3243) у L028 задано `single_table_references=qualified`. Во втором случае выбран вариант без изменения поля: [квалификация через табличную переменную требует псевдонима](https://learn.microsoft.com/en-us/sql/t-sql/data-types/table-transact-sql?view=sql-server-ver16). Исправление запроса не оценивается.
- Проверены формат, охват и контрольные суммы файлов. SQL не исполнялся; парсер, линтер и СУБД не запускались. Ожидания не означают, что конкретная версия SQLFluff уже проходит эти проверки.

## Границы примеров

- [#5443](https://github.com/sqlfluff/sqlfluff/issues/5443): расположение `NOT NULL` взято из описанного автором рабочего запроса. [Справочник MySQL 8.0](https://dev.mysql.com/doc/refman/8.0/en/create-table.html) показывает другой порядок; все перестановки атрибутов не предполагаются допустимыми.
- [#1936](https://github.com/sqlfluff/sqlfluff/issues/1936): исходное обозначение диалекта — `spark3`. Пример относится к [таблицам Delta](https://docs.delta.io/delta-update/), а не к любой установке Spark.
- [#3429](https://github.com/sqlfluff/sqlfluff/issues/3429): у каждого вида автоинкремента задана пара параметров по [синтаксису Redshift](https://docs.aws.amazon.com/redshift/latest/dg/r_CREATE_TABLE_NEW.html). Возможность их опускать не проверяется.
- [#4510](https://github.com/sqlfluff/sqlfluff/issues/4510): использован только числовой суффикс после дефиса. Смешанный суффикс, начинающийся с цифры, не включён из-за [лексических ограничений GoogleSQL](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/lexical).
- [#1911](https://github.com/sqlfluff/sqlfluff/issues/1911): проверяется команда удаления из воспроизведения в [базовом диалекте SQLFluff](https://docs.sqlfluff.com/en/stable/reference/dialects/ansi), а не соответствие строгому стандарту ANSI.
