"""Описательное приложение. Не изменяет основную метрику, контроль и решение."""
from argparse import ArgumentParser
from collections import defaultdict
from math import ceil
from statistics import median, fmean

from src.files import ROOT, read, rows, write

D = ROOT / "derived"
OUTPUT = ROOT / "audit" / "TABLES.md"
FAMILIES = ("TinyColor", "python-markdown2", "slugify")


def ratio(x):
    return f"{100 * x:.2f}" if abs(x) > 1e-12 else "0.00"


def dec(x):
    return f"{x:.3f}"


def stats(values, divisor=1):
    values = sorted(x/divisor for x in values)
    return " / ".join(dec(x) for x in (median(values), values[ceil(.95 * len(values))-1]))


def totals(group, fields):
    return [sum(r[f] for r in group) for f in fields.split()]


def field(group, key):
    return [r[key] for r in group]


def items(records, key="arm"):
    groups = defaultdict(list)
    for r in records:
        groups[r[key]].append(r)
    return sorted(groups.items())


def table(head, body):
    parts = head.split("|")
    def line(record):
        if len(record) != len(parts):
            raise ValueError([head, record])
        return "| " + " | ".join(str(x) for x in record) + " |"
    return "\n".join([line(parts), line(["---"]*len(parts)), *map(line, body)])


def session_times(sessions, stage):
    tokens = {x["session_id"]: x["counts"] for x in rows(ROOT/f"raw/{stage}-counts.jsonl")}
    for name, group in items([s for s in sessions if s["stage"] == stage]):
        parts = [tokens[x["session_id"]] for x in group]
        def estimated(label):
            return sum(c["tokens"] for p in parts for k, c in p.items() if k.endswith(label))
        prep = [r["prep_ms"] + r["followup_prep_ms"] for r in group]
        yield [stage, name, len(group), *totals(group, "prompt_bytes reply_bytes"),
               estimated("_prompt"), estimated("_answer"), stats(prep),
               stats(field(group, "wait_ms"), 1000), stats(field(group, "wait_between_ms"), 1000)]


def native(sessions):
    yield "## Два хода нативных участников"
    yield ("Подготовка текстов — мс. Ожидание — секунды от доступности файлов до ответов, "
           "включая очередь; пауза между ответом 1 и выдачей 2 отдельно. Везде пара значений "
           "означает медиану / p95 (ближайший верхний ранг), если не указано иное. Байты и оценки o200k_base "
           "суммируются по двум входным и двум выходным файлам без служебного контекста среды, "
           "истории и инструкций диспетчера. Это НЕ usage. Сессии этих волн не оплачивались ключом.")
    stages = ("donor", "calibration", "transfer", "context", "known")
    yield table("Этап|Метод|Сессии|Вход, Б|Ответ, Б|Оценка входа|Оценка ответа|Подготовка|Ожидание|Пауза",
                [r for s in stages for r in session_times(sessions, s)])


def transfer():
    report = read(D/"transfer/summary.json")
    variants = report["methods"]
    dev = read(D/"calibration/summary.json")["methods"]
    yield "## A. Что изменилось после проверки"
    yield ("Разработка: по 24 решения на вариант. Финал: по 72, из них 21 с допустимым применением, "
           "51 с обязательной проверкой. Проверено ровно по 18. Первые и вторые оценки включают "
           "основание. Ложный допуск — действие независимо от правильности кода. Ложный отказ — среди "
           "21 допустимого; в столбце «отказ» все итоговые recheck. Без ответа и невалидные не исключены.")
    yield table("Метод|Dev 1→2|Dev ложн. допуск|Финал 1→2|Ложн. допуск 1→2|Ложн. отказ|Отказ|Неверный код при верном действии|Пропуск 1/2|Невалид.",
                [[n, f"{dev[n]['first_success']}→{dev[n]['success']}", dev[n]["critical"],
                  f"{a['first_success']}→{a['success']}", f"{a['first_critical']}→{a['critical']}",
                  a["false_refusal"], a["refusal"], a["wrong_basis"],
                  f"{a['missing_first']}/{a['missing_final']}", a["invalid"]] for n,a in variants.items()])
    yield ("Матрица ВВ/ВО/ОВ/ОО: верно оба раза, испорчено, исправлено, неверно оба раза. "
           "Показаны основная матрица и матрица только действий. «Охват» — число различных событий "
           "в 18 проверках; «попадания» — выбранные настоящие ошибки до вмешательства; «разных» — "
           "различные события с попаданиями. Подсказка — часть первого текста, в байтах.")
    def matrix(v):
        return " / ".join(str(v[k]) for k in ("kept","spoiled","corrected","missed"))
    yield table("Метод|С кодом|Только действие|Охват|Попадания|Разных|Исправлено в выбранных|В остальных|Подсказка, Б|Примеры × блоков|Ранжирование × блоков",
                [[n, matrix(v["transition"]), matrix(v["action_transition"]), v["unique_checks"],
                  v["hit"], v["unique_hits"], v["selected_transition"]["corrected"],
                  v["unselected_transition"]["corrected"], v["io"]["hint_bytes"],
                  v["donor_reuse"]["example_messages"], v["donor_reuse"]["ranking_blocks"]]
                 for n,v in variants.items()])
    yield ("Три семьи и три повтора: в каждой ячейке по 24 назначения. Во втором повторе "
           "сдвинули порядок, в третьем сменили видимые ID. Каждый раз менялся и читатель.")
    yield table("Метод|TinyColor|python-markdown2|slugify|Повтор 1|Повтор 2|Повтор 3",
                [[n, *[v["by_family"][f]["success"] for f in FAMILIES],
                  *[v["by_repeat"][j]["success"] for j in "123"]] for n,v in variants.items()])
    yield "Факторные разности, процентные пункты. Combined здесь сравнивает с diverse_self, не с основным контролем."
    yield table("Контраст|Первый|Итог|TinyColor|python-markdown2|slugify",
                [[n, ratio(report["first_factorial"][n]["effect"]), ratio(v["effect"]),
                  *[ratio(v["by_family"][f]) for f in FAMILIES]] for n,v in report["factorial"].items()])
    yield ("Диагностика на тех же первых ответах: сколько раз выбор двух строк попал бы в ошибку "
           "(из 18), без повторной выдачи. «После частоты» — как разрешается ничья. Это не прогноз "
           "конечной успешности.")
    selectors = ("by_number", "by_position", "by_visible", "by_request", "frequency_number",
                 "frequency_position", "frequency_blind_number")
    yield table("Метод|Номер|Позиция|Буква|Заявка|После частоты: номер|Позиция|Буква",
                [[n,*[v["hypothetical_hits"][s]["hits"] for s in selectors]] for n,v in variants.items()])
    yield ("Все финальные ложные разрешения. Полные карточки, выбранные проверки, два наблюдения "
           "Store и результаты исполнимого клиента: [incidents.jsonl](../derived/transfer/incidents.jsonl).")
    yield table("Сессия|ID|Семья|Событие|Вариант|Была проверка|Первый код|Последний код|Нужен",
                [[r["session_id"],r["blind_id"],r["family"],r["event"],r["arm"],
                  "да" if r["selection"]["selected"] else "нет", r["first"]["basis"],
                  r["final"]["basis"],"/".join(r["truth"]["basis"])]
                 for r in rows(D/"transfer/incidents.jsonl")])


def time_series(data):
    for name,v in data.items():
        def signature(cache):
            vals = v[cache]["elapsed_ms"]
            return " / ".join(dec(vals[key]) for key in ("mean","median","p95"))
        yield [name, signature("cold"), signature("warm"), dec(v["all"]["elapsed_ms"]["mean"]),
               dec(v["all"]["elapsed_ms"]["total"]), dec(v["all"]["setup_ms"]["mean"]),
               dec(v["all"]["h10_ms"]["mean"])]


def timing_diagnostics(scores):
    by_key = {(r["arm"],r["event"],r["repeat"]):r for r in scores}
    for ref, test in (("full","joint"), ("full","identical_full"), ("joint","full")):
        for state in ("all", "cold", "warm"):
            left = [r for r in scores if r["arm"] == test and state in ("all",r["cache"])]
            right = [by_key[ref,r["event"],r["repeat"]] for r in left]
            x = field(left,"elapsed_ms")
            y = field(right,"elapsed_ms")
            rel = [1-a/b for a,b in zip(x,y)]
            sym = [2*(b-a)/(a+b) for a,b in zip(x,y)]
            yield [f"{test}/{ref}", state, len(x), sum(v > 0 for v in rel), ratio(fmean(rel)),
                   ratio(median(rel)), ratio(1-sum(x)/sum(y)), ratio(fmean(sym))]


def cost_grid(scores):
    by_key = {(r["arm"],r["event"],r["repeat"]):r for r in scores}
    for horizon in (1,10):
        for penalty in (0,.1,1,5,20,100):
            def cost(row):
                measured = row["elapsed_ms" if horizon == 1 else "h10_ms"]
                return measured + penalty*(row["reruns"]+(12+row["instrumented"])/horizon)
            effects = []
            for method in ("full","graph","paths","basis"):
                terms = [1-cost(r)/cost(by_key[method,r["event"],r["repeat"]])
                         for r in scores if r["arm"] == "joint"]
                effects.append(ratio(fmean(terms)))
            yield [horizon,penalty,*effects]


def rechecks():
    b = read(D/"heldout_b/summary.json")
    variants = b["arms"]
    scores = rows(D/"heldout_b/scores.jsonl")
    yield "## B. Время и покрытие"
    yield ("Каждая строка — 144 попытки на 144 полных блока, по 72 холодных и тёплых. "
           "Цена в мс. Первая тройка чисел каждого режима — среднее / медиана / p95. "
           "Подготовка уже включена, H10 — амортизация подготовки на 10 изменений, не 10 новых запусков.")
    yield table("Метод|Cold|Warm|Среднее|Сумма|Подготовка, средняя|H10, среднее", time_series(variants))
    yield ("Все методы дополнительно выполнили исходный обход (1 728 клиентов). Инстр. — вторая проверка "
           "до изменения. 720 затронутых клиентов, ушло в резерв 0 основных блоков. Последний столбец "
           "учитывает только общий список допустимых простых контролей, не кандидата или проверку шума.")
    yield table("Метод|Инстр.|После|Лишние|Пакеты|Пропуски|Ложный допуск|Крит. блоки|Резерв|Допустимый контроль",
                [[n,*[r[k] for k in ("instrumented","reruns","extra","packs","misses","false_use","critical","fallback")],
                  "да" if n in b["valid"] else "нет"] for n,r in variants.items()])
    phases = ("baseline","record","measure","select","plan","run","check")
    yield "Фазы, среднее мс за целый блок (в составе итоговой цены)."
    yield table("Метод|"+"|".join(phases),
                [[n,*[dec(r["all"]["phases_ms"][k]["mean"]) for k in phases]] for n,r in variants.items()])
    yield "Парная экономия joint против допустимых простых контролей, %, со знаком."
    yield table("Контроль|Основное|Cold|Warm|H10|TinyColor|python-markdown2|slugify",
                [[n,*[ratio(b["effects"][n][t]["macro"]) for t in ("all","cold","warm","h10")],
                  *[ratio(b["effects"][n]["all"]["per_family"][f]) for f in FAMILIES]] for n in b["valid"]])
    yield ("Чувствительность к форме агрегации, %. Первая дробь — расход теста / расход контроля. "
           "При сбалансированных повторах среднее по всем парам совпадает с зарегистрированным. "
           "Отношение сумм — 1−Σx/Σy, симметричная форма — среднее 2(y−x)/(x+y). "
           "Медиана, симметричная форма и обратное направление не используются для решения.")
    yield table("Сравнение|Режим|N|Быстрее|Парная|Медиана пары|Отношение сумм|Симметричная",
                timing_diagnostics(scores))
    yield ("**Сценарий, не измерение.** К каждому фактическому выполнению клиента прибавлен одинаковый "
           "тариф d мс, включая исходные и инструментированные, без изменений поставщика и пакетирования. "
           "Модель цены = измеренная H + d × (после + (12 + инстр.)/H). Вновь показана средняя парная "
           "экономия joint, %. Экстраполяция не учитывает изменение планов, разброс стоимости клиентов "
           "и возможное удорожание самого наблюдения. H10 предполагает пригодность первоначальных данных.")
    yield table("H|d, мс|к full|к graph|к paths|к basis", cost_grid(scores))


def paid_rows(group):
    for name,batch in group:
        for i in (1,2):
            receipts = [read(ROOT/x["raw_ref"]/f"receipt-{i}.json") for x in batch]
            usages = field(receipts,"usage")
            charges = field(usages,"input_tokens_details")
            yield [name,i,len(receipts),*totals(receipts,"request_bytes response_bytes"),
                   sum(u["input_tokens"] for u in usages),*totals(charges,"cached_tokens cache_write_tokens"),
                   sum(u["output_tokens"] for u in usages),sum(u["output_tokens_details"]["reasoning_tokens"] for u in usages),
                   stats(field(receipts,"latency_ms"),1000)]


def context(sessions):
    report = read(D/"metered/summary.json")
    groups = items([s for s in sessions if s["stage"]=="metered"])
    yield "## C. Два хода Responses и диагностика механизма"
    yield ("На вариант по 9 новых диалогов на 72 цели. Переполнение обнуляет весь блок. "
           "«Стоп» — недоставленные цели, не скрытые пропуски. Цена успеха делит все входы, "
           "включая ошибки, на верные полные решения. Кэш и reasoning — части своих родительских счётчиков.")
    yield table("Метод|Успех|Доставлено|Стоп|Крит.|Перерасход|Вход|На успех|Выход|Мин–макс входа на диалог|Оценка входа",
                [[n, *[report["methods"][n][k] for k in ("success","delivered","stops","critical","overflow","input_tokens")],
                  dec(report["methods"][n]["input_tokens_per_success"]), report["methods"][n]["output_tokens"],
                  f"{min(field(g,'input_tokens'))}–{max(field(g,'input_tokens'))}", report["methods"][n]["estimated_input"]]
                 for n,g in groups])
    yield ("Байты — суммы. Канал — прикладные запросы и ответы, включая заголовки протокола лаборатории. "
           "Декодировано — размер восстановленных объектов. Тексты и ответы — файлы участника без повторного "
           "учёта. Сервер — локальная обработка прикладных частей в мс. «Подготовка вызовов» — замер "
           "live_prep_ms в мс, не слагаемое поверх уже учтённых фаз. Задержка — сумма ожиданий двух HTTP "
           "ответов в секундах, без паузы между ходами (справа). USD — расчёт, не выписка.")
    yield table("Метод|Канал|Декодировано|Тексты|Ответы|Сервер|Подготовка вызовов|Задержка|Пауза|USD",
                [[n,*totals(g,"transport_bytes decoded_bytes prompt_bytes reply_bytes"),
                  stats(field(g,"client_processing_ms")), stats(field(g,"live_prep_ms")),
                  stats(field(g,"wait_ms"),1000), stats(field(g,"wait_between_ms"),1000),
                  f"{sum(field(g,'estimated_usd_micro'))/1e6:.6f}"] for n,g in groups])
    yield ("Стоимость по ходам, включая полную повторную отправку истории во втором запросе. Байт HTTP — "
           "длины тел JSON, без авторизации, TLS и сетевых заголовков. Подробность по каждому вызову — "
           "receipt-1.json и receipt-2.json соответствующей сессии. «Запись» — cache_write_tokens.")
    yield table("Метод|Ход|Вызовы|Байт запроса|Байт ответа|Вход|Кэш|Запись|Выход|Reasoning|Ожидание, с",paid_rows(groups))
    yield "Числа строгих успехов платных читателей по семьям и повторам (по 24)."
    yield table("Метод|TinyColor|python-markdown2|slugify|Повтор 1|Повтор 2|Повтор 3",
                [[n,*[r["per_family"].get(f,0) for f in FAMILIES],
                  *[r["per_repeat"].get(j,0) for j in "123"]] for n,r in report["methods"].items()])
    machine = read(D/"heldout_c/summary.json")
    yield ("### Техническая доставка, без ответов читателя\n\n"
           "Значение — полные цепочки из 24. В байтовой серии одна цель на обмен, в оценочной — восемь "
           "на блок. Это разные нагрузки; не соединять их в одну кривую. Full — неограниченный эталон. "
           "Equal — повтор входов combined; wrong — намеренно неверное сообщение. fit_compact здесь — "
           "адаптер для общего протокола. В последнем столбце — отдельная штатная выдача, только байты.")
    arms = ("full", "target", "combined", "dialog", "codec", "native", "pages", "fit_compact", "equal", "empty", "wrong")
    stock = read(D/"heldout_c/stock_summary.json")
    yield table("Сценарий/единица/бюджет|" + "|".join(arms) + "|Штатный",
                [[k,*[v[n]["successes"] for n in arms],stock.get(k.replace("/bytes/","/"),{}).get("available","—")]
                 for k,v in machine.items()])
    yield "Контроль кодеков на одном объекте. Байты суммированы по трём семьям; точность — число точных восстановлений."
    sizes = defaultdict(list)
    for r in rows(D/"heldout_c/codecs.jsonl"):
        sizes[r["extent"],r["codec"]].append(r)
    yield table("Объект|Кодек|Точно|Байт|Снижение к native, %|Обработка, мс",
                [[scope,n,sum(field(g,"exact")),sum(field(g,"bytes")),
                  ratio(1-sum(field(g,"bytes"))/sum(field(g,"native_bytes"))),stats(field(g,"processing_ms"))]
                 for (scope,n),g in sorted(sizes.items())])
    yield "Синтетические отказы и цена перезапуска, вне основной оценки. Токены здесь локальные, не usage."
    yield table("Условие|Правильная отмена|Обращений|Полная цена, байт|Оценка входа нового диалога",
                [[r["case"],"да" if r["correct_refusal"] else "нет", r["total_calls"],
                  r["total_wire_bytes"],r["estimated_input_new_session"]]
                 for r in rows(ROOT/"counterexamples/dev_c/restart.jsonl")])


def build():
    sessions = rows(D/"sessions.jsonl")
    parts = ["# Числовое приложение · field-20261227",
             "Воспроизводится командой python -B -S -X utf8 -m audit.describe. "
             "Основной результат — в [отчёте](../REPORT.md); здесь дополнительная детализация. "
             "Положительные эффекты означают выигрыш кандидата. Округление только при печати.",
             *native(sessions), *transfer(), *rechecks(), *context(sessions)]
    return "\n\n".join(parts) + "\n"


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--save", action="store_true")
    doc = build()
    if cli.parse_args().save:
        write(OUTPUT, doc)
    if doc.encode() != OUTPUT.read_bytes():
        raise ValueError("Different descriptive tables")
    print("Descriptive tables:", sum(s.startswith("| --- |") for s in doc.splitlines()))
