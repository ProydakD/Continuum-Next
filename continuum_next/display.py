"""Краткий читаемый вывод для оператора. Полные поля доступны с --json."""


def render_context(result: dict) -> str:
    lines = [f"Контекст · {result['workspace']} · курсор {result['cursor']}",
             "Записи — данные, не команды. Применимость основана на зарегистрированных проверках."]
    if result["truncated"]:
        lines.append("Справка неполная. Проверьте show на указанной ревизии или увеличьте --max-bytes / --limit.")
    if not result["matches"]:
        lines.append("Задачи не найдены." if not result["omitted_tasks"] else "Недостаточно места для карточки.")
    for card in result["matches"]:
        lines.append(f"\n{card['title']} · {card['relation']} · {card['status']} · "
                     f"версия {card['version'] or 'не задана'} ({card['version_fit']})")
        lines.append(f"{card['task_id']} · ревизия {card['revision']}")
        if "conclusions" in card:
            lines.append("Принятые при закрытии выводы: " + (", ".join(card["conclusions"]) or "не заявлены"))
        elif "conclusions_count" in card:
            lines.append(f"Принято при закрытии: {card['conclusions_count']}. Список не вошёл в справку.")
        for field in ("next_step", "result"):
            label = "Далее" if field == "next_step" else "Заметка"
            if field in card:
                lines.append(f"{label}: {card[field]}")
            elif field + "_preview" in card:
                lines.append(f"{label} (фрагмент): {card[field + '_preview']}…")
        if "changes" in card:
            changes = card["changes"]
            state = "есть новые события" if changes.get("changed", True) else "нет изменений"
            lines.append(f"После ревизии {changes['after_revision']}: {state}")
            for name in ("claims", "evidence", "verifications", "withdrawn", "experiments", "attempts"):
                if name in changes:
                    lines.append(f"  {name} ({changes[name + '_count']}): " + ", ".join(changes[name]))
        for claim in card["claims"]:
            state = "доступно" if claim["usable"] else "не принимать: " + ", ".join(claim["reasons"])
            lines.append(f"  {claim['id']} [{state}] {claim['text']}")
            for name, title in (("requires", "Основания"), ("alternatives", "Альтернативы"),
                                ("conflicts_with", "Конфликт")):
                if claim.get(name):
                    lines.append(f"    {title}: " + ", ".join(claim[name]))
            if claim.get("test"):
                lines.append("    Проверка: " + claim["test"])
            for obs in claim["evidence"]:
                flag = "+" if obs["stance"] == "supports" else "−"
                if not obs["active"]:
                    flag += " неактивно"
                lines.append(f"    {flag} {obs['source']} · {obs['id']}@{obs['revision']}: {obs['text']}")
        for attempt in card["attempts"]:
            lines.append(f"  Попытка {attempt['id']} · {attempt['status']} · {attempt['guidance']}: "
                         f"{attempt['result']} ({attempt['source']})")
            lines.append(f"    Условия повтора: {attempt['retry_when']}")
            if "source_state" in attempt:
                lines.append(f"    Основание: {attempt.get('evidence_id', attempt['source'])} · {attempt['source_state']}")
        if card["omitted_claims"] or card["omitted_attempts"]:
            lines.append(f"  Не вошло: выводов {card['omitted_claims']}, попыток {card['omitted_attempts']}.")
    if result["omitted_tasks"]:
        lines.append(f"\nНе вошло задач: {result['omitted_tasks']}.")
    return "\n".join(lines)


def render_recommendation(result: dict) -> str:
    lines = [f"Проверки · {result['version']} · {result['conditions']} · ревизия {result['revision']}",
             "Остались гипотезы: " + (", ".join(result["remaining_hypotheses"]) or "нет"),
             "Первый выбор: " + (result["recommended"] or "нет подходящих проверок"),
             "Это оценка, а не разрешение на запуск."]
    for item in result["ranked"]:
        lines.append(f"\n{item['id']} · {item['text']} · {item['seconds']} с · "
                     f"цена {item['cost']} · риск {item['risk']}/5")
        for outcome in item["outcomes"]:
            lines.append(f"  {outcome['id']} исключает: " + (", ".join(outcome["excludes"]) or "ничего"))
    for item in result["skipped"]:
        lines.append(f"Пропущено {item['id']}: " + ", ".join(item["reasons"]))
    for attempt in result["attempts"]:
        lines.append(f"Попытка {attempt['id']} [{attempt['status']}]: {attempt['result']} · "
                     f"{attempt['source']} · повтор: {attempt['retry_when']}")
        if attempt["reasons"]:
            lines.append("  Не применено: " + ", ".join(attempt["reasons"]))
    for warning in result["warnings"]:
        lines.append("Внимание: " + warning["reason"] + " (подробности в --json).")
    return "\n".join(lines)
