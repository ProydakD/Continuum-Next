"""Описательный отчёт по затратам P3. Не добавляет статистических сравнений."""
from collections import defaultdict
import gzip
import json
from pathlib import Path


def table(folder):
    metrics = json.loads((folder / "metrics.json").read_bytes())
    columns = ("S0", "S1", "E0", "E1", "N0", "N1", "FIX", "RESET", "B2", "LIST")
    totals = defaultdict(lambda: [0, 0, 0])
    with (gzip.open(folder / "trials.jsonl.gz") as trials, gzip.open(folder / "judge.jsonl.gz") as judges,
          gzip.open(folder / "assignments.jsonl.gz") as assignments):
        for trial, verdict, task in zip(map(json.loads, trials), map(json.loads, judges),
                                       map(json.loads, assignments), strict=True):
            assert trial["id"] == verdict["id"] == task["id"]
            for end in (20, 50, 100):
                if task["step"] <= end:
                    row = totals[task["history"], task["project"], task["strategy"], end]
                    row[0] += verdict["solved"]
                    row[1] += trial["elapsed_ns"]
                    row[2] += task["solvable"]
    print("# P3 · время и проигрывающие траектории\n")
    print("Только описание после завершения. Время в мс. В первом столбце времени учтены все попытки "
          "и один раз общая подготовка 1 833,466 мс. Остальные интервалы вложены, повторно не прибавлять. "
          "Поисковый вызов без допустимого метода тоже учитывается. Токены, кеш и тариф: null (0/2400 на строку).\n")
    independent = json.loads((folder.parent / "d2/p3-first.json").read_bytes())
    projects = sorted({p for h, p, a, end in totals})
    for history in ("own", "shared", "middle"):
        print(f"## {history}\n")
        print("|Ветвь|Всего|Чтение|Журнал|Совет|Проба|Обновление|Вызовы планировщика / пробы|Ошибочные советы / выданные|Прямые|Предотвращено|")
        print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        summary = metrics["histories"][history]["horizons"]["100"]
        for arm in columns:
            record = independent["histories"][history]["100"]["arms"][arm]
            timing = summary["arms"][arm]["time"]
            assert sum(totals[history, p, arm, 100][1] for p in projects) + metrics["prepare_ns"] == timing["cumulative_ns"]
            values = [timing[k + "_ns"] / 1e6 for k in ("cumulative", "read", "setup", "planner", "tool", "update")]
            print("|" + arm + "|" + "|".join(f"{n:.3f}" for n in values)
                  + f'|{record["planner_calls"]["total"]} / {record["calls"]["total"]}'
                  + f'|{record["bad_advice"]} / {record["advice"]}|{record["direct"]}|{record["prevented"]}|')
        print("\nДля каждой пары без устойчивой окупаемости — до трёх траекторий с потерей качества "
              "либо времени к шагу 100, сначала самые большие потери решений, затем времени. "
              "Счёт в ячейке: решений A : B / решаемых и Δ мс (A−B) с начала. Общая подготовка сокращается в разности. "
              "Показаны только существующие потери. Это иллюстрации, не новая выборка.\n")
        print("|A/B|Проект|20|50|100|")
        print("|---|---|---|---|---|")
        for pair, result in summary["comparisons"].items():
            if "/" not in pair or result["payback"]["elapsed_ns"]["sustained"] is not None:
                continue
            left, right = pair.split("/")
            losses = []
            for p in projects:
                trace = []
                for end in (20, 50, 100):
                    a, time_a, n = totals[history, p, left, end]
                    b, time_b, count = totals[history, p, right, end]
                    assert n == count
                    trace.append(f"{a} : {b} / {n}; {(time_a - time_b) / 1e6:+.3f}")
                if a < b or time_a > time_b:
                    losses.append((a - b, time_b - time_a, p, trace))
            for _, _, p, trace in sorted(losses)[:3]:
                print(f"|{pair}|{p}|" + "|".join(trace) + "|")
        print()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    table(Path(__file__).resolve().parent / "trials")
