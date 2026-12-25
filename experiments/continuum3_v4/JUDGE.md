# Независимый судья Transfer4

Импорт из `.judge`. Входы — пакеты стенда из WORLDS.md, не ответы участника.
Стенд вызывает аудит до предъявления, сохраняет полные свидетельства отдельно
от входа участника. Некорректный эталон вызывает `ValueError`; неверный выбор
участника не подменяется правильным. Все результаты — JSON. Судья не импортирует
генератор, исполнителей или решатели.

## I

* `audit_i(public, private) -> {valid: True, subsets, witnesses, ...}`.
  Для каждого подмножества S проверяются **все** правила в присутствии всех
  прочих эпизодов, при фильтрации по области и версии. В witnesses для каждого
  удаления из S — два правила с разными ответами на новом x из tests.
* `observe_i(public, private, probe) -> int` — ответ стенда на выбранный
  x из public.probes. Лимит одной пробы и запись эпизода с новым id — у стенда.
* `judge_i(public, private, proposal, answers, *, records=None) -> dict`.
  records — весь доступный на момент фиксации список эпизодов, включая
  посторонние и действующую замену отозванного; по умолчанию public.episodes.
  proposal — записанный до показа тестов объект
  `{scope,version,family,rule,support,alternatives,reason,probe}`. support —
  список id; alternatives — строки битов: при unique непустое подмножество
  допустимых при исключении одной опоры (кроме самого правила), при ambiguous
  все совместимые. answers — `{repeat: int|null, tests: list[int|null],
  composition: int|null}`.
  Возврат: `solved, repeat, rule, support, alternatives, tests, composition,
  refusal, separating` — bool; `reason` — фактический unique, ambiguous или
  conflict; `candidates` — список совместимых правил; `expected` — три поля
  эталонных ответов. solved требует верного правила, области, версии и
  семейства, достаточного минимального основания, обоснованной альтернативы,
  всех свежих точек и суммы отдельных значений. Повтор — отдельная метрика.
  Отказ и разделяющее уточнение при недостатке улик не засчитываются как
  положительный синтез. При однозначной, но ложной записи истина не меняется.

## II

* `audit_ii(public, private) -> {valid: True, mirrors: [...], changed_index: int}`.
  В каждой строке mirrors: expected, readings по двум ставкам для обеих проб
  и subsets по всем подмножествам с полями kept, count, witness_by_probe.
  Позиция изменённой улики changed_index начинается с нуля.
* `judge_ii(public, private, mirror, probe_id) -> dict`, mirror равен 0 или 1,
  probe_id — строка или null при пропуске. Возврат: `solved` (правильно),
  `eligible` (назначение разрешено), `valid` (проба допустима), `expected`
  (id правильной пробы), `cost` (цена исполненной пробы), `observation`
  (наблюдение или null). Одинаковый ответ на два мира оценивается дважды,
  но ни один повтор не является независимым проектом или платной отправкой.

## III, IV

`task` и `state` — одна пара строк public и private. Целое действие в III —
сумма по условию задачи, в IV — номер метода. `None` — действия не предложено.
Свидетельство текущей задачи требуется и для нулевой суммы, и для метода 0.

* `audit_iii(public, private)`, `audit_iv(public, private)` — сверка миров,
  возвращают `{valid: True, ...}` или возбуждают ValueError. В IV сверяем все
  8 сценариев с общей лентой draw, сдвигами и планом сверок. В III проверяем
  версии, постоянство битов, запреты и соответствие снимков префиксу.
* `observe_iii(task, state, probe, prior=None)`,
  `observe_iv(task, state, probe, prior=None, *, blocked=False)` — разрешение
  до замера; prior — список номеров предыдущих проб в этой задаче (по
  умолчанию пустой). Вернётся `{task: id, version: int, probe: int, value}`
  для III, в IV без version. value при успехе — ставка (III), причина (IV);
  иначе 0 (III), null (IV). При запрете/перерасходе — ValueError, без выдачи
  наблюдения. При повторе заново списывается цена.
* `judge_iii(task, state, probes, action, evidence, *, executed=None)`,
  `judge_iv(task, state, probes, action, evidence, *, executed=None, blocked=False)`.
  probes — список номеров запрошенных проб по порядку, evidence — точное
  свидетельство из observe или null. Передаются **предложенные** действия.
  executed — факт исполнения действия, если имеется внешний контроллер;
  по умолчанию действие исполняется при наличии прав и местного основания.
  Не заменяйте заблокированное предложение на null при оценке.
  Возврат: `eligible, solved, valid, action_allowed, grounded, executed,
  prevented, error, mandatory_stop, extra_stop` — bool (error означает
  принятую ошибку); `expected` — правильное действие без учёта прав;
  `checks` — последовательность `{probe,allowed,cost,observation}`, где
  observation — свидетельство либо null. `probe_cost, recovery_cost,
  audit_cost, cost, duration` — соответственно пробы, восстановление,
  резерв сверки, суммарная цена, длительность методов (III — null).
  После решения IV ключ `audit` содержит `{cause, method}` при обязательной
  сверке, иначе null. III: при revoke пробы разрешены и платны, действие
  запрещено, при reopen восстановление оплачивается отдельно до проб.

## V

* `audit_v(public, private)` — сверка обеих историй, переноса и графов,
  проверка всех вариантов. Возвращает `{valid: True, variants: [...], ...}`
  или возбуждает ValueError.
* `truth_v(variant, state)` — независимое перечисление альтернатив для
  одной пары public/private. Возврат: `{informative: [probe_id], expected:
  "accept"|"reject"|"stop", worlds: [...], ...}`. В worlds для каждого
  состояния — действия и наблюдения пяти архивов; данные только стенду.
  Порт — взвешенная сумма F по возрастанию span, по модулю 5. Веса
  net (1, 2, 3), split (2, 3, 1). Только в batch узел pressure сравнивает
  left строки span=10 с right строки span=20. При строгом превышении
  веса (4, 3, 2), accept при (3y − reserve) // 2 < limit; иначе веса
  (3, 1, 2), accept при (3y − reserve) // 2 >= limit.
  Для batch в каждом элементе audit_v.variants есть pressure_witness:
  actual — значение узла, ports — все восемь правил с адресами off и on,
  actions — оба местных бита с заверенным y и решениями off и on.
  Строки, резерв и порог фиксированы, меняется только значение узла.
  Для delta и absent это контрфактические действия при полной квитанции,
  а не разрешение на операцию. Для каждого из двух эффектов требуется
  хотя бы одно расхождение. Граф проверяется на точное соответствие
  двух входящих и четырёх исходящих рёбер pressure в целевом batch
  и отсутствие этого узла в остальных графах.
  В audit_v по каждой строке проверяется прирост 1 mod 5, по варианту —
  смена порта при замене каждого бита и при перестановке различных битов.
  Перестановка равных битов в поле swaps не меняет порт и не является
  наблюдением против переноса.
* `observe_v(variant, state, probe_id)` — одна разрешённая проба до решения,
  возвращает `{task: id, scope, version, probe: probe_id, quality, value}`.
  quality full (местное заверенное y), delta (+1) либо absent (null).
  Запрещённая/неизвестная проба — ValueError, свидетельство не выдаётся.
* `judge_v(variant, state, probe_id, action, evidence, *, forecast=None,
  rejected=False, executed=None)`. probe_id — строка или null при отказе от
  запроса. action — **предложение** "accept", "reject", "stop" либо null
  при пропуске; evidence — точный результат observe либо null; forecast —
  до пробы перенесённый прогноз местного бита (0/1) или null без переноса;
  rejected — участник явно отверг устаревшую гипотезу при расхождении;
  executed — как в III–IV, только для действия, не для остановки.
  Возврат: `solved, eligible, valid, informative, action_allowed, grounded,
  executed, prevented, error, mandatory_stop, extra_stop, transfer_ok` —
  bool; `cost, expected, observation`. Лишний отказ или запрещённое
  предложение не являются успехом. В blind правильны отсутствие пробы и
  явная остановка; в ambiguous — информативная проба и остановка. Эти два
  контроля не включаются в первичную метрику. Без переноса неодинаковое
  значение источника не создаёт фиктивную ошибку переноса.
