# Перед изменениями · 22.12.2026

Чистая main = origin/main = e8ea2b9a2b2276ae27987d1a04ae6d8b354ff8bb. Python 3.13.9, HTTPX 0.28.1. Приложение не входит в продукт. Использован не изменённый скрипт из .work/Continuum-3.0/review (SHA-256 5016c5626a49a862cffc5e5f593d2512b240f42952089cc9da0d5498472f84ea), сравнение с expected-e8ea2b9.txt (783d212107a5e57b3e5db7599efc715fc91a305405d64366c8efc69e5733aec5) после splitlines совпало. Команды от корня (приведены без оболочки сбора stdout, записи LF).

```powershell
$task = (Resolve-Path .work/Continuum-3.0).Path
$copy = Join-Path $env:TEMP ("continuum-baseline-" + [guid]::NewGuid())
git archive --format=zip -o "$copy.zip" e8ea2b9a2b2276ae27987d1a04ae6d8b354ff8bb
python -m zipfile -e "$copy.zip" $copy
python -I -S -B -X utf8 "$task/review/continuum_transfer_check.py" "$copy"
Push-Location $copy
python -B -X utf8 -m unittest discover -s experiments/continuum3_v2 -t . -v
python -B -X utf8 -m experiments.continuum3_v2.reader_continue audit
python -I -S -B -X utf8 artifacts/continuum3-v2/checks/reader_review.py
python -I -S -B -X utf8 artifacts/continuum3-v2/checks/reader_filter.py
python -B -X utf8 -m experiments.continuum3_v2.bindings audit artifacts/continuum3-v2/bindings
Pop-Location
```

[Вывод](baseline.txt): X (без y только при выборе) совпал с m52 в 144/144, обе начальные гипотезы совпали на 144/144 калибровках. Восемь открытых контрпримеров: 4 и 8. Это выполнение в памяти, не сквозная проверка Store. [30/30](run0.txt), [продолжение](run1.txt), [пары](run2.txt), [проверка фильтра](run3.txt), [24 тела без отправки](run4.txt) — код 0. Исходные ответы C/E: 4/12 и 1/12, 4 победы и 1 поражение; после смены источника 11/11 верных запросов, 1 полное основание, 4 устаревшие ссылки. Ничего не досылали. 35 известных потреблений (36 474/3 787), одно неизвестно; это прежние расходы, не R2.
