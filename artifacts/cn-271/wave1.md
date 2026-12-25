# 2.7.1 — волна 1

База main 7940fff141ddd054cd996d32508b098edc7d7456. Старые три расхождения
воспроизведены. См. logs/before.stdout и logs/negative.stdout. На копии
кандидата и wheel 2.7.1 расхождений нет, совместимость 1280/1280 в каждом
сравнении; OpenAPI 140/140. Wheel SHA256:
4a227eb80250cb07536a7900edd0c31f30c25c8c96c54f58c1202552e6a2de5a.
Сводка P3: p3/comparison.json, 72 000 назначений, 0 изменённых выборов.
Проверить окончание suites.py, QA и откат до фиксации.
Платные запросы продукта: 0.

    $w=Join-Path $env:TEMP 'c4-7940fff'
    & "$w/v/Scripts/python.exe" -I -B -X utf8 .work/CN271-T4/check_compat.py --repo "$w/candidate" --expect 2.7.1 --wheel (Get-Item artifacts/cn-271/wheel/*.whl).FullName

