# 059 · Повтор подтверждения при возврате источника

В impact.plan входной отпечаток observed и элемент changes названы одинаково. Возможные проверки: сравнить структуру preview, повторить confirm либо проверить смену соседнего сигнала.

Выбор: проверить повтор confirm для A → B → A в ручном и автоматическом режимах. Перезапись отпечатка меняет и тип поля, и идентичность запроса.

На временном Store повтор scan и до правки дал applied, repeated, но measurements в scan и impact был dict вместо отпечатка и отсутствующего поля соответственно. Проверил смену пути при совпадающем пине: `python -m unittest discover -s tests -p test_review_lab.py` до правки — ConflictError not raised. В impact.plan отделил запись возврата от входного отпечатка. После: 4 OK, отказ атомарен, valid confirm и повтор работают. `python -m unittest tests.test_watch.WatchTests.test_return_without_an_intermediate_observation`: 1 OK. Старые неподтверждённые планы возврата потребуют нового preview.

**Исправлено.** При возврате A → B → A подтверждение больше не переносится на другой watch с тем же результатом.
