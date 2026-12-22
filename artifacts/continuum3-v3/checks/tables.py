"""Воспроизводимые таблицы с первичными знаменателями и накопленными ценами."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(BASE.parents[1]))
from experiments.continuum3_v3.codec import file_hash, load, require


def fmt(x, digits=2):
    if x is None:
        return "—"
    return f"{x:.{digits}f}".replace(".", ",")


def histogram(counts):
    return "; ".join("нет" if k == "never" and len(counts) == 1 else f"{k}: {v}"
                     for k, v in sorted(counts.items(), key=lambda row: int(row[0]) if row[0].isdigit() else 99))


def tables(split):
    raw = BASE / split / "result.json"
    detail = load(HERE / f"details-{split}.json")
    extra = detail["series"]
    require(extra["sha256"] == file_hash(raw), "detail source mismatch")
    saved = load(raw)
    s = saved["summary"]
    lines = []

    def section(title, text=""):
        lines.extend([title, ""])
        if text:
            lines.extend([text, ""])

    def table(labels, rows):
        labels = labels.split("|")

        def render(row):
            require(len(row) == len(labels), "unexpected table column")
            return "| " + " | ".join(map(str, row)) + " |"

        lines.extend([render(labels), render(["---"]*len(labels))])
        lines.extend(render(row) for row in rows)
        lines.append("")

    section("# Числа опыта · " + split, f"[Итог]({split}/result.json) · [детализация](checks/details-{split}.json) "
            f"· [исходные записи]({split}/records/). Независимых единиц в каждом направлении: "
            f"{len(saved['units'])}. Цена — внешние синтетические измерения. Время физическое, отдельно. "
            "Прочерк вместо деления на ноль. Таблицы сформированы из записей, не переписаны вручную.")
    section("## Парные эффекты", "Для качества и ошибок указано изменение в п.п., для цены — экономия в %. "
            "В/П/Н — выигрыши, потери, ничьи по целым единицам. Для ошибок меньше лучше. "
            "95% интервал: парный процентильный bootstrap, 10 000 выборок, seed 31020261222. "
            "Вырожденные интервалы описывают только эту конструкцию.")
    effects = []

    def effect(label, metric, lower=False):
        w, l = metric["wins"], metric["losses"]
        if lower:
            w, l = l, w
        low, high = [fmt(x*100) for x in metric["ci95"]]
        effects.append((label, metric["n"], fmt(metric["estimate"]*100), f"[{low}; {high}]",
                        f"{w}/{l}/{metric['ties']}"))

    for name in ("relevant-strong", "p2-p2_off", "p2-relevant"):
        c = s["contrasts"][name]
        effect(name + ", решения (1)", c["accuracy"])
        effect(name + ", ошибки (1)", c["wrong"], True)
        effect(name + ", пробы (2)", c["probe_saving"])
        effect(name + ", полная цена (2)", c["full_saving"])
    for name in ("H24-H0", "plan-none", "plan-note"):
        c = s["paired_history"][name]
        effect(name + ", решения", c["solved"])
        effect(name + ", ошибочные действия", c["dangerous"], True)
        effect(name + ", цена", c["meters"])
    for name, obj in extra["history"].items():
        for group, row in obj.items():
            label = {"three": "3 входа", "four": "4 входа", "all": "все"}[name]
            if name != "all":
                effect(f"{label}, {group}, цена", row["meters"])
            effect(f"{label}, {group}, обе решили", row["coincident"]["saving"])
        effect(label + ", H24 с общим префиксом", obj["shared"]["with_paid_prefix"])
        effect(label + ", прочие числовые узлы", extra["decomposition"][name]["other_numeric_saving"])
    effect("R2−R1, решения", s["reader_pairs"]["correct"])
    effect("R2−R1, ошибки", s["reader_pairs"]["wrong"], True)
    table("Контраст|n|Δ|95%|В/П/Н", effects)
    section("## III. Открытие и публикация", "К — калибровка только судье. «Польза» — первая проба, "
            "однозначно различающая текущие гипотезы без прошлого. «Ош.» и «отказ» относятся к предложению "
            "до фильтрации, «доп.» — ошибка, прошедшая местный контроль до скрытой проверки.")
    for b in ("1", "2"):
        section("### Лимит: " + b)
        table("Режим|Решено/n|Польза|Ош.|Доп.|Отказ|Перв.|Прошл.|Проб|К|Восст.|Всего|На задачу|На решение",
              [(name, f"{x['solved']}/{x['n']}", x["useful"], x["wrong"], x["accepted_error"], x["refused"],
                x["initial"], x["prior"], x["probes"], x["calibration"], x["restoration"], x["meters"],
                fmt(x["per_task"]), fmt(x["per_solved"])) for name, modes in s["blocks"].items() for x in [modes[b]]])
    section("### Варианты P2", "Вне первичных четвёрок. «Старое» — попытки с неверной ссылкой. Отказ "
            "при несовместимом источнике обязателен и не равен решению.")
    table("Вариант|Задано|Решено|Правомерный отказ|Ош.|Старое|Блокировано|Проб|Восст.|Всего",
          [(k, r["n"], r["solved"], r["justified"], r["wrong"], r["stale_attempt"], r["filtered"], r["probes"],
            r["restoration"], r["meters"]) for k, r in s["blocks"]["p2"].items() if not k.isdigit()])
    section("### Вызовы функций · оба главных лимита", "Суммы по обеим постановкам, не новые наблюдения. "
            "Пик — добавочные байты под tracemalloc в вызове, не RSS процесса. Число public.evaluate "
            "не охватывает произвольные вычисления и не заменяет время.")
    rows = []
    for name, entries in s["blocks"].items():
        def total(k):
            return sum(entries[i][k] for i in ("1", "2"))
        rows.append((name, total("inferences"), total("evaluations"), total("input_bytes"), total("output_bytes"),
                     max(entries[i]["peak"] for i in ("1", "2")), fmt(total("choose_ns")/1e6),
                     fmt(total("publish_ns")/1e6)))
    table("Режим|candidates|evaluate|Вход, Б|Выход, Б|Пик, Б|Выбор, мс|Публикация, мс", rows)
    section("## II. Общее прошлое и самостоятельное накопление",
            "Цена shared относится только к вопросам 25–32, включая все отказы. Отдельно: 24 вопроса "
            f"общего префикса — {extra['history']['all']['shared']['prefix']} замеров; "
            f"при построении нерелевантного контроля ещё {extra['history']['all']['shared']['additional_irrelevant']}. "
            "В own входят все 32 вопроса с собственными затратами. Повтор — новая пара измерений ранее "
            "встречавшейся области, не синоним бесполезной пробы.")
    for group in ("shared", "own"):
        section("### " + group)
        rows = s["history"][group]
        table("Режим|Решено/n|Отказы|Ош.|Перв.|Проб|Восст.|К|Повтор|Всего|На задачу|На решение",
              [(k, f"{v['solved']}/{v['tasks']}", v["refusals"], v["errors"], v["initial"], v["probes"],
                v["restoration"], v["calibration"], v["repeated"], v["meters"], fmt(v["per_task"], 3),
                fmt(v["per_solved"], 3)) for k, v in rows.items()])
        table("Режим|События|Байт событий|Вход, Б|Выход, Б|Просмотр пар|Вызовы|DSL|Журнал, с|Всё, с",
              [(k, v["journal_events"], v["journal_bytes"], v["input_bytes"], v["output_bytes"], v["scanned"],
                v["calls"], v["executions"], fmt(v["journal_ns"]/1e9), fmt(v["ns"]/1e9)) for k, v in rows.items()])
    section("### Разложение по проектам", "Экономия H0 минус H24, в замерах. Слагаемые не пересекаются. "
            "В «прочие» включена оплата восстановления. В общих решённых задачах исключено всё, "
            "где одна ветвь не дала ответа. Это описательное сравнение, а не новый основной знаменатель.")
    table("Число входов|H0|H24|Δ|Выбор поля|Отзыв|Прочие|Общих решений|H0 на них|H24 на них",
          [(key, d["H0"]["meters"], d["H24"]["meters"], diff["meters"], diff["selector"], diff["revoked"],
            diff["rest"], both["tasks"], both["baseline"], both["candidate"])
           for key, d in extra["decomposition"].items() for diff in [d["saving_decomposition"]]
           for both in [extra["history"][key]["shared"]["coincident"]["totals"]]])
    section("### Траектории: замеры / решения / отказы / ошибки", "Итоги накоплены от первого эпизода "
            "и суммированы по проектам. Число назначений в столбце = номер эпизода × число проектов.")
    ns = ["4", "8", "12", "16", "20", "24", "32"]
    table("Режим|" + "|".join(ns), [[k, *[" / ".join(str(curve[i].get(field, 0)) for field in
          ("meters", "solved", "refusals", "errors")) for i in ns]] for k, curve in s["own_curves"].items()])
    section("### Когда дешевле, чем none", "Эпизод: число проектов. Строгое преимущество до конца; "
            "паритет означает не меньше решений и правильных действий, не больше ошибок и опасных действий.")
    table("Режим|Впервые|Устойчиво|Устойчиво при паритете|Тогда же по времени",
          [(k, *(histogram(v[field]) for field in ("first_less", "sustained", "sustained_at_parity",
                                                     "sustained_wall_at_parity")))
           for k, v in extra["trajectories"].items()])
    section("## I. Один и тот же заказ на каждом снимке",
            f"Общая подготовка {extra['seeds']['meters']} замеров, {fmt(extra['seeds']['seed_ns']/1e9)} с. "
            "Новых замеров на чтение нет. R2 и R3 дважды проверяют актуальность в Store. R4 читает "
            "подготовленный JSON; обслуживание по событиям проверяется отдельно.")
    table("Ветка|Верно|Вход, Б|Выводов заново|Чтений|Операций|Выбор, мс|Применение, мс|Из них чтение, мс",
          [(k, s["readers"][k].get("correct", 0), v["bytes"], v["reconstructed"], v.get("reads", 0),
            v.get("operations", 0), fmt(v["selection_ns"]/1e6), fmt(v["application_ns"]/1e6),
            fmt(v.get("read_ns", 0)/1e6)) for k, v in extra["readers"].items()])
    section("## Ресурсы и пропуски", "Время — сумма по единицам, не длительность параллельного запуска. "
            "Размер — сжатые первичные записи. Контрольные точки вне передаваемой серии.")
    table("Этап|Сумма, с|Байт", [(k, fmt(v["wall_ns"]/1e9), v["bytes"]) for k, v in extra["stages"].items()])
    c = extra["coverage"]
    lines.extend([f"Испытаний III: {c['block_records']}; вызовов {c['block_calls']}; технических пропусков "
                  f"{c['block_skips']}. Прочтений R: {c['reader_arms']}. Отдельных вопросов H: {c['h_questions']}; "
                  f"вызовов {c['h_calls']}; пропусков {c['h_skips']}. Дополнительный пик памяти отдельного "
                  f"вызова, байт: " + ", ".join(f"{k} {v}" for k, v in extra["measured_worker_peak"].items()) + ".",
                  "", "Парные переходы и абсолютные разности по каждой единице сохранены в "
                  f"[детализации](checks/details-{split}.json) и [сводке]({split}/result.json)."])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    name = sys.argv[1]
    require(name in ("open", "selection", "final"), "wrong split")
    contents = tables(name).encode()
    if name == "final":
        output = BASE / "tables.md"
        if not output.exists():
            with output.open("xb") as fp:
                fp.write(contents)
        require(contents == output.read_bytes(), "tables differ from results")
    print(json.dumps({"split": name, "bytes": len(contents)}))
