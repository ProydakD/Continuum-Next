# Continuum · состояние работ

- База: 2.2.0, `0f19fe3`. Временные профили; рабочий MCP, домашняя память и удалённый репозиторий не меняются.
- 22.12.2026: воспроизведён общий отзыв в двух Git worktree. До: main после локального подтверждения — recheck/recheck/false/use; после: use/use/true/use. Тест: `python -m unittest discover -s tests -p test_review_scope.py -v`.
- 2.3.0 принято локально: код `9dc10b5`, [проверки](acceptance-23.md), [переход](upgrade-23.md). 266 успешных тестов и один пропуск, Stock Audit 39/39; установленный wheel прошёл CLI и 2 MCP. Проверка: `python -I tools/check_wheel_23.py` из отдельного venv с wheel[mcp].
- Отдельный стенд [3.0](../experiments/continuum3/README.md) зафиксирован `c45d4bb`. Открытые offline/wrong: 4 мира × 2 режима, обрыв и продолжение, 15 тестов и повторный аудит пройдены. Проверка: `python -m experiments.continuum3.runner audit artifacts/continuum3-offline`.
- Контроль по плану `933e39e` завершён. [Результаты и расход](../artifacts/continuum3-live/README.md): 57 запросов gpt-6-luna, 40 820 входных / 5 456 выходных токенов. У новых авторов принято 0/8 правил. Входы B–E одинаковы, эффект раннего знания не установлен. Повторный аудит трёх серий и регрессия 2.3 пройдены.
- Проверка без API: `python -m experiments.continuum3.report artifacts/continuum3-live`. Следующий эксперимент — C/E и смена версии на новых мирах с двумя заранее проверенными правилами, чтобы отделить чтение от ошибок авторов. Не запущен.
