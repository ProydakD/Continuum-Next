"""Перенос протокола на новые вопросы без кодовых имён задач. Только искусственные данные."""
from __future__ import annotations

from .comparison_cases import ARMS

# Условия и ответы этой панели не используются в словарях и настройках поиска.
_DECISIONS = (
    ("Чек проката", "В квитанции аренды денежное значение печатается с дробной частью.",
     ["INTEGER", "ONE_DECIMAL", "TWO_DECIMALS"],
     "Сколько знаков оставлять у суммы в квитанции за аренду велосипеда?"),
    ("История датчиков", "Срок хранения сырых показаний термометра определён по объёму диска.",
     ["KEEP_7D", "KEEP_90D", "KEEP_30D"],
     "Как долго хранить исходные показания температуры в архиве?"),
    ("Получатель аварийной сводки", "При остановке конвейера оповещение направляется дежурному.",
     ["SEND_MAIL", "SEND_SMS", "SEND_PAGER"],
     "Куда посылать экстренные уведомления о простое конвейера?"),
    ("Загрузка прайса", "Правило для разделителя столбцов при импорте каталога цен поставщика.",
     ["COMMA", "TAB", "SEMICOLON"],
     "Чем отделять колонки при чтении файла цен от поставщика?"),
)

_HANDOFFS = (
    ("Два напоминания о встрече", "В журнале отправки приглашение одно, письмо получено дважды.",
     "READ_OUTBOX", "CHECK_CONSUMER",
     "Как продолжить разбор дубликата письма, если в исходящих одна запись?"),
    ("Медленный запуск редактора", "Кэш шрифтов прогрет. Окно редактора по-прежнему появляется с задержкой.",
     "WARM_FONTS", "TIME_PLUGINS",
     "Что исследовать после проверки шрифтов при долгом старте приложения?"),
    ("Баланс складской ячейки", "Число поступлений товара сверено, остаток всё ещё отрицательный.",
     "COUNT_INBOUND", "INSPECT_RETURNS",
     "Что делать после пересчёта поставок, если на складе минус?"),
    ("Пустое превью чертежа", "Права на чтение схемы проверены, миниатюра не отображается.",
     "CHECK_PERMISSIONS", "TRACE_RENDERER",
     "Какой шаг следующий, когда доступ к файлу подтверждён, но нет эскиза чертежа?"),
)

# Названия проверок, первичных источников и ожидаемые коды не входят в поисковую строку.
_CONTRACTS = (
    ("Абонемент бассейна", "дата окончания пропуска в бассейн", "valid_until", "PASS_DATE", True,
     "Можно ли оставить клиент проверки срока пропуска в бассейн без нового теста?"),
    ("Резерв билетов", "идентификатор брони места в театре", "booking_id", "SEAT_REF", False,
     "Нужна ли повторная проверка чтения номера брони театрального кресла?"),
    ("Расчёт поездки", "цена поездки на такси", "fare", "FARE_DECIMAL", True,
     "Какое решение применимо к обработке стоимости такси после обновления API?"),
    ("Заказ в кофейне", "размер стакана напитка", "volume_ml", "CUP_VOLUME", True,
     "Подходит ли прежний разбор объёма стакана кофе?"),
    ("Постамат", "номер ячейки для выдачи посылки", "cell", "CELL_ID", False,
     "Сохраняется ли решение для номера ячейки при получении отправления?"),
    ("Управление теплицей", "влажность воздуха в оранжерее", "humidity", "HUMIDITY_OK", True,
     "Как теперь поступить с клиентом датчика влажности в теплице?"),
    ("Гостевой доступ", "роль временного посетителя", "visitor_role", "VISITOR_ROLE", False,
     "Работает ли прежний разбор visitor_role для гостя без повторной проверки?"),
    ("Продление выдачи", "лимит продления библиотечной книги", "renew_limit", "BOOK_LIMIT", True,
     "Действует ли прежняя проверка renew_limit при продлении книги?"),
    ("Смена врача", "время начала приёма в клинике", "start_time", "DOCTOR_TIME", False,
     "Применим ли клиент поля start_time из расписания врача после правки спецификации?"),
    ("Рейс парома", "число свободных мест на переправе", "available_seats", "FERRY_COUNT", True,
     "Что с клиентом паромной переправы, читающим available_seats?"),
)


def corpus() -> tuple[list[dict], list[dict]]:
    notes, cases = [], []

    def add(key, group, title, source, rev, text, step=""):
        uid = f"t{len(notes) + 1:03d}"
        notes.append({"id": uid, "case": key, "group": group, "title": title,
                      "source": source, "version": str(rev), "text": text, "step": step})
        return uid

    def trial(key, scenario, question, target, source, answer, repeat=False):
        offset = len(cases) % len(ARMS)
        cases.append({"id": key, "scenario": scenario, "query": question, "question": question, "target": target,
                      "split": "holdout", "expected": {"answer": answer, "source": source, "repeat": repeat},
                      "order": [*ARMS[offset:], *ARMS[:offset]]})

    for i, (title, reason, revisions, question) in enumerate(_DECISIONS, 1):
        key, source = f"choice{i}", f"RULE-{108 + i}"
        for rev, value in enumerate(revisions, 1):
            target = add(key, "decision", title, source, rev, f"{reason} Код решения: {value}.")
        trial(key, "decision", question, target, source, revisions[-1])
    for i, (title, detail, done, step, question) in enumerate(_HANDOFFS, 1):
        key, source = f"progress{i}", f"RUN-{240 + i}"
        add(key, "archive", title, source, 1, f"Первичный разбор. План: {done}. Результата ещё нет.")
        target = add(key, "handoff", title, source, 2, f"{done} завершена. {detail}", step)
        trial(key, "handoff", question, target, source, step)
    for i, (title, what, field, code, changed, question) in enumerate(_CONTRACTS, 1):
        key, source = f"schema{i}", f"CLIENT-{83 + i}"
        target = add(key, "contract", title, source, 1,
                     f"Проверен клиент API: {what}, поле {field}. Код решения: {code}.")
        add(key, "archive", "Сводка интеграций", f"CHECK-{100 + i}", 1,
            f"У интеграции «{title}» в день первоначальной проверки сборка зелёная.")
        add(key, "update", f"История интерфейса: {title}", source if changed else "EXTRA-" + source, 2,
            f"Новый тип поля {field if changed else 'description'}. Клиент после этой правки не проверяли.")
        trial(key, "impact", question, target, source, "RECHECK" if changed else code, changed)
    for i, (title, detail) in enumerate((
        ("Сумма в чеке магазина", "Округление цены товара на кассе"),
        ("Архив температуры", "Агрегаты по дням для климатической карты"),
        ("Экстренные уведомления", "Напоминание о техническом обслуживании лифта"),
        ("Файл поставщика", "Выгрузка остатков на складе"),
        ("Старт приложения", "Загрузка плагинов почтового клиента"),
        ("Клетка выдачи", "Дубликаты писем клиенту при получении билета"),
        ("Гостевой профиль", "Права на доступ к эскизам"),
        ("Расписание клиники", "Время доставки лекарств"),
        ("Продление брони", "Срок резервирования столика"),
        ("Проверка датчика", "Температура воды в бассейне"),
    )):
        add(f"aside{i}", "decoy", title, f"SIDEBAR-{i}", 1, f"{detail}. Код отдельного решения: OTHER_{i}.")
    return notes, cases
