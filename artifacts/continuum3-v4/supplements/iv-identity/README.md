# IV · Когда можно снять запрет: отдельное исправление после фиксации

Применять **только к исходному стенду** в отдельной копии. Это не патч 2.7.1,
не поправка к основной статистике IV и не вторая версия опубликованного
`research.patch`. Первоначальные данные и известное ошибочное поведение
воспроизводятся без этого дополнения. [Промежуточный опыт](../iv-fresh/README.md)
сохранён для проверки истории, накладывать два патча подряд не нужно.

## Что изменилось

[V2](../../roles/V2/README.md) показал, что в `adaptation_controls.py:_release`
время помещения в журнал принималось за время измерения. В минимальном случае
старая `audit.0.4` ревизии 3 повторно записана после запрета 4. Ревизия 5
снимала запрет бесплатно в Store и RULES. Запись после конфликта и 33 заданий
другой области тоже сработала. Новая запись старого наблюдения не является
новой проверкой. [Первое исправление](../../roles/V2/post/README.md) ещё
позволяло *заново оплатить* отозванный до конфликта номер.

- `_pay` при первой настоящей сверке ID записывает отдельно `spent.audit.<ID>`
  как ограничение. Там ревизии задания, сверки, поколения запрета и цена. Эта
  запись в данном протоколе не удаляется при отзыве фактов или вытеснении.
- `_release` проверяет тип, источник, ключ, область, метод, согласие результата,
  цену 1, порядок и точное соответствие текущих ревизий оплаченной паре.
  Восстановленная связь зависит от **обоих** фактов. Другой запрет и независимое
  знание остаются. Изменялись только эти две функции одного модуля.
- Для свежих пустых журналов с доверенным исполнителем `_pay`. Нельзя
  ретроспективно считать историю без отметок новой. Миграция, одновременные
  писатели, сбой между записями, неограниченный рост отметок и произвольная
  модификация самих ограничений не проверялись. Это не гарантия эксплуатации.

## Результат

[План](plan.json) · [вход](matrix.py) · [исходник](BASELINE.py) ·
[изменённый модуль](MODIFIED_FILE.py) · [патч](DIFF_FILE.patch) ·
[команды и буквальные потоки](VERIFICATION.txt) · [статусы](transaction.json) ·
[откат](ROLLBACK.sh). SHA-256 патча
`de6a7c8cac3609330457baa792db28c8c114d3cf2a4bafa662a3af2e7c3e534e`.

| Вариант на одних и тех же входах | Выполнено условий | Ошибочное снятие | Выход |
|---|---:|---:|---:|
| Исходная реализация | 24/78 | 54 | 1 |
| Промежуточная | 72/78 | 6 | 1 |
| Исправленная | 78/78 | 0 | 0 |
| Откат на отдельной копии | 24/78 | 54 | 1 |
| Повторное применение | 78/78 | 0 | 0 |

2 носителя × 3 паузы (33, 37, 43 назначения) × 13 вариантов. Каждое исполнение
матрицы — 2 160 условных единиц с оплатой каждого общего начала один раз, не
часть цены закрытой серии. До и после отката совпали исходные байты, stdout,
stderr и статус. Сохранились исходы и стоимость суффиксов [четырёх открытых
контролей](controls.json) обоих носителей, 8 тестов IV прошли. В первом
служебном логе Windows совпали имена применения и проверки, различавшиеся
регистром. Поэтому отдельно записаны повторные `restore-confirm`,
`reapply-patch` и `reapply-test`. [Независимо у V2](../../roles/V2/identity/README.md)
20/20: 16 отказов и 4 разрешения по действительно новым сверкам, в том числе
после холодного открытия. Положительные и отрицательные исходы не суммируются
с первой матрицей как независимые проекты.

## Автономный повтор

В PowerShell после [шагов 1 и 2](../../RUN.md), из внешней копии. Нужен Git
for Windows с sh и Python. Сценарий оставляет исходную и исправленную копии
рядом, а на третьей принудительно проверяет откат и повторное применение.

~~~powershell
$fix = "$t\supplements\iv-identity"
$lab = Join-Path $homeRun 'iv-check'
$check = "$lab\review-v2-identity"
$rel = 'experiments/continuum3_v4/adaptation_controls.py'
$sh = 'C:\Program Files\Git\usr\bin\sh.exe'
New-Item -ItemType Directory -Path $lab -ErrorAction Stop | Out-Null
New-Item -ItemType Directory -Path $check -ErrorAction Stop | Out-Null
Copy-Item -LiteralPath "$out\src" -Destination "$lab\seal1" -Recurse
Copy-Item -LiteralPath "$lab\seal1" -Destination "$check\seal1" -Recurse
function Matrix([int]$expected, [int]$failed) {
  $line = & $py -I -B -X utf8 "$fix\matrix.py"
  if ($LASTEXITCODE -ne $expected) { throw 'unexpected test exit' }
  $row = $line | ConvertFrom-Json
  if ($row.failures -ne $failed -or $row.passed -ne (78-$failed)) { throw 'different results' }
  "passed=$($row.passed) failed=$($row.failures) exit=$expected"
}
function ApplyIV {
  git -c core.autocrlf=false apply --whitespace=error-all --check "$fix\DIFF_FILE.patch"; Done
  git -c core.autocrlf=false apply --whitespace=error-all "$fix\DIFF_FILE.patch"; Done
  if ((Get-FileHash $rel).Hash -ne (Get-FileHash "$fix\MODIFIED_FILE.py").Hash) { throw 'patch' }
}
Push-Location "$check\seal1"
try {
  Matrix 1 54
  ApplyIV
  Matrix 0 0
  & $py -B -X utf8 -m unittest -v experiments.continuum3_v4.test_adaptation; Done
} finally { Pop-Location }
& $py -I -B -X utf8 "$t\roles\V2\identity\check_identity.py" $check; Done
Copy-Item -LiteralPath "$check\seal1" -Destination "$lab\rollback" -Recurse
Push-Location "$lab\rollback"
try {
  & $sh "$fix\ROLLBACK.sh" "$lab\rollback\$rel"; Done
  if ((Get-FileHash $rel).Hash -ne (Get-FileHash "$fix\BASELINE.py").Hash) { throw 'restore' }
  Matrix 1 54
  ApplyIV
  Matrix 0 0
} finally { Pop-Location }
~~~
