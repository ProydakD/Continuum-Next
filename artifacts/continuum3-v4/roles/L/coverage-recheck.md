# L · повтор после замечания S, 24.12.2026

База отладки 7940fff. Прежняя сводка open-check.json не заменялась.
В `pilot_score.py:228–233` полнота оплаченной серии проверялась только
по состоянию очереди. Подтверждённый контрпример: в открытой серии из
четырёх проектов при одной общей H0-квитанции со статусом incomplete
ожидалось false, получено true. Состояние COMPLETE у самой очереди верное:
все слоты уже учтены, повтор запрещён.

Исправление: требуются API, COMPLETE и отсутствие technical_missing во
всех пяти режимах. В примере покрытие 38/40, два технических пропуска.
Состояние и сумма расходов не изменились. На полностью полученной серии
признак true для метки API, false для mock. Без квитанций и при всех
квитанциях incomplete эффект null. Если нет ни одного полностью оценённого
проекта в сравнении, не вычисляются также интервал и тест Мак-Немара.

Проверка без сети на генераторе open и имитаторе. Метка API подставляется
только во вход автономного пересчёта в оперативной памяти.

* До исправления: `python -B -X utf8 -m unittest -v experiments.continuum3_v4.test_pilot.PilotQueueTests.test_paid_incomplete_receipt_does_not_complete_model_series`
  — код 1, `AssertionError: True is not false`.
* После: `python -B -X utf8 -m unittest -v experiments.continuum3_v4.test_pilot`
  — код 0, 20/20. Условия запуска, как в README этой роли, с кэшем o200k_base.

SHA-256:

* pilot_score.py — ca21db283af3dd2b9dd15ab6c715e946f21543e6f3c25d3c833361e88fbb9746
* test_pilot.py — d212d4f17fc54a45c07d9615eff7524290f0de6add4c8691939d70d383a7ac81
* PILOT.md — 49a9aaaaf23a4bfdc25261b7149fc1e2ecca87e0ac023f6df575ac4ca30eaaf2
* Неизменённый pilot_queue.py — 78a72d2cb9d3986fa0f915f57362538af7c53fff7b9bc36cddad1f8e60c0d8b2
