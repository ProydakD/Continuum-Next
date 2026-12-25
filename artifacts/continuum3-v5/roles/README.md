# Разделение ролей

[Квитанции запусков и хеши](index.json) · [перенесённые ссылки](links.json).
Это отчёты исполнителей в момент передачи работы. Позднейшие результаты
координатора и закрытые серии — в [сводке](../REPORT.md), а не в ранних записках.
Отдельные отчёты ссылаются на исходные рабочие каталоги `W` (`.work/t5`) и `K`
(переданный комплект), не включённые в архив. Личные пути скрыты. Ссылки на код
и публичные данные переведены на расположение в поставке, на закрытые материалы
превращены в обозначения локальных путей. Приведённые выходные SHA исходной
и передаваемой записок могут различаться, численные выводы не переписаны.

| Работа | Ответственные и выход |
|---|---|
| Изменение, независимые тесты, независимое решение | [fix_plan](fix_plan/REPORT.md), [fix_tests](fix_tests/REPORT.md), [release_qa](release_qa/REPORT.md) · принятый пакет в отдельном `artifacts/cn-272` |
| Миры, истина, статистика до запуска | [worlds](worlds/REPORT.md), [oracle](oracle/REPORT.md), [stats](stats/REPORT.md) |
| Реальные проекты и приёмщик | [corpus](corpus/REPORT.md), [js_eval](js_eval/REPORT.md) |
| Общее хранилище и самостоятельный соперник | [memory](memory/REPORT.md), [sql](sql/REPORT.md) |
| Политики и нагрузка | [applicability](applicability/REPORT.md), [false_evidence](false_evidence/REPORT.md), [model_eval](model_eval/REPORT.md), [routing](routing/REPORT.md), [architecture](architecture/REPORT.md) |
| Протокол сообщений, отдельный советник | [transport](transport/REPORT.md), [adviser](adviser/REPORT.md) |
| Передача между процессами, проверка до раскрытия | [journey](journey/REPORT.md), [prereg_review](prereg_review/REPORT.md) |
| Два рецензента после фиксации исходов | [replay](replay/REPORT.md), [counterexamples](counterexamples/REPORT.md) |

Только координатор запускал платную часть, интегрировал независимые реализации,
отвечал за потоки назначений и траектории, итоговые проверки, упаковку и Git.
Условия запуска агентских ролей не определяют модель поставщика API.
