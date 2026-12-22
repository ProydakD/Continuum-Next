# Continuum · состояние работ

- База: 2.2.0, `0f19fe3`. Временные профили; рабочий MCP, домашняя память и удалённый репозиторий не меняются.
- 22.12.2026: воспроизведён общий отзыв в двух Git worktree. До: main после локального подтверждения — recheck/recheck/false/use; после: use/use/true/use. Тест: `python -m unittest discover -s tests -p test_review_scope.py -v`.
- 2.3.0 принято локально: код `9dc10b5`, [проверки](acceptance-23.md), [переход](upgrade-23.md). 266 успешных тестов и один пропуск, Stock Audit 39/39; установленный wheel прошёл CLI и 2 MCP. Проверка: `python -I tools/check_wheel_23.py` из отдельного venv с wheel[mcp].
- Дальше: исследовательский прототип отдельно в experiments/continuum3, офлайн → план расходов → контроль → аудит. Расход API: 0.
