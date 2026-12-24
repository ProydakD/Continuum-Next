"""Пересчёт без доступа к исходным модулям, SQLite, Node или модели."""

from __future__ import annotations

import json
from math import ceil

from .protocol import METHODS, STRATEGIES, digest, registered, require, write


def records(path):
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        obj = json.loads(line)
        require(obj["id"] not in result, "duplicate assignment")
        result[obj["id"]] = obj
    return result


def load(out, jobs, manifest):
    rows, judges = (records(out / f"{name}.jsonl") for name in ("trials", "judges"))
    expected = {job["id"] for job in jobs}
    require(rows.keys() <= expected and judges.keys() <= expected, "unregistered assignment")
    known = {}
    for job in jobs:
        key, family, step = job["id"], job["family"], job["step"]
        row, judge = rows.get(key), judges.get(key)
        current = family, step
        if judge is not None:
            require(judge["plan"] == manifest["plan"] and judge["snapshot"] == job["snapshot"]
                    and judge["solvable"] is True and not judge["refusal_required"] and not judge["stale_risk"],
                    "judge input mismatch")
            if judge["verified"]:
                reference = dict(snapshot=job["snapshot"], measurement=judge["measurement"])
                require(known.setdefault(current, reference) == reference, "inconsistent paired measurements")
        if row is None:
            continue
        require(all(row[k] == v for k, v in job.items()) and row["plan"] == manifest["plan"],
                "assignment or snapshot mismatch")
        history = row["prefix"]
        require(row["prefix_hash"] == digest(history) and len(history) == step - 1
                and all(previous == known.get((family, number)) for number, previous in enumerate(history, 1)),
                "wrong, future or missing history")
        require(row["recommended"] == row["selected"] and set(row["candidates"]) <= set(METHODS)
                and (row["selected"] is None or row["selected"] in row["candidates"]),
                "unexpected method")
        require(row["processes"] == 1 + int(bool(row["selected"])) and row["repeats"] == 0
                and row["recorded"] == (row["status"] == "observed")
                and row["observed_tests"] <= (job["count"] + 1) // 2, "unexpected resource usage")
        require(all(type(v) is int and v >= 0 for v in row["timing_ns"].values())
                and sum(row["timing_ns"].values()) == row["elapsed_ns"], "invalid timing")
        if judge is not None:
            require(judge["trial"] == digest(row), "judge/trial mismatch")
            require((not judge["slice_ok"] or judge["verified"] and row["status"] == "observed"
                     and row["recorded"] and row["exit"] == 0) and
                    int(judge["slice_ok"]) == int(judge["agrees"]) + int(judge["missed_defect"]),
                    "inconsistent verdict")
    return rows, judges


def summarize(jobs, rows, judges, successes, prep_ns):
    trials = [rows[j["id"]] for j in jobs if j["id"] in rows]
    assessed = [judges[r["id"]] for r in trials if r["id"] in judges]
    elapsed = sorted(r["elapsed_ns"] for r in trials)
    total = sum(elapsed)
    n = len(jobs)
    wins = sum(j["id"] in successes for j in jobs)
    return dict(assigned=n, observed=len(trials), assessed=len(assessed), agreed=wins,
                missed_defects=sum(j["missed_defect"] for j in assessed),
                refused=sum(row["status"] == "refused" for row in trials),
                required_refusals=0, stale_risk=0, repeats=sum(row["repeats"] for row in trials),
                recorded=sum(r["recorded"] for r in trials), node_calls=sum(r["processes"] for r in trials),
                store_calls=sum(r["store_calls"] for r in trials), bytes_read=sum(r["bytes_read"] for r in trials),
                timing_ns={k: sum(r["timing_ns"][k] for r in trials)
                           for k in ("memory", "recommend", "probe", "update", "judge")},
                total_ns=total, p50_ns=elapsed[ceil(len(elapsed) * .5) - 1] if elapsed else None,
                p95_ns=elapsed[ceil(len(elapsed) * .95) - 1] if elapsed else None,
                ns_per_success=total / wins if wins and len(elapsed) == n else None,
                with_preparation_ns_per_success=(total + prep_ns) / wins if wins and len(elapsed) == n else None,
                tokens=None, price=None, queue_ns=None, human_ns=None, token_coverage=[0, n], price_coverage=[0, n])


def recount(out):
    plan, jobs, manifest = registered(out)
    rows, judges = load(out, jobs, manifest)
    successes = {key for key, verdict in judges.items() if key in rows and verdict["agrees"]}
    totals = {s: summarize([j for j in jobs if j["strategy"] == s], rows, judges, successes, plan["preparation_ns"])
              for s in STRATEGIES}
    pairs = dict(wins=0, losses=0, ties=0, incomplete=0)
    examples, ahead = {}, []
    elapsed = {key: plan["preparation_ns"] for key in STRATEGIES}
    for index in range(0, len(jobs), 2):
        pair = {j["strategy"]: j["id"] for j in jobs[index:index + 2]}
        if not all(key in rows and key in judges for key in pair.values()):
            pairs["incomplete"] += 1
            continue
        require(rows[pair["S0"]]["candidates"] == rows[pair["N1"]]["candidates"], "unpaired candidates")
        s, n = (pair[k] in successes for k in STRATEGIES)
        outcome = "ties" if s == n else "wins" if n else "losses"
        pairs[outcome] += 1
        if s != n:
            examples.setdefault(outcome, pair)
        for strategy in STRATEGIES:
            elapsed[strategy] += rows[pair[strategy]]["elapsed_ns"]
        ahead.append(elapsed["N1"] < elapsed["S0"] and pairs["wins"] >= pairs["losses"])
    s0, n1 = (totals[s] for s in STRATEGIES)
    delta = (n1["agreed"] - s0["agreed"]) * 100 / s0["assigned"]
    complete = not pairs["incomplete"] and all(j["verified"] for j in judges.values())
    first = ahead.index(True) + 1 if complete and any(ahead) else None
    last_behind = max((i for i, yes in enumerate(ahead, 1) if not yes), default=0)
    sustained = last_behind + 1 if complete and ahead[-1] else None
    metrics = dict(plan=manifest["plan"], pairs=pairs, delta_pp=delta, strategies=totals, examples=examples,
                   complete=complete, first_time_advantage=first, sustained_from=sustained,
                   preparation_ns=plan["preparation_ns"], preparation_calls=plan["preparation_calls"])
    write(out / "metrics.json", metrics)
    excluded = sum(panel["excluded"] for panel in plan["panels"])
    initial = sum(panel["excluded_initial"] for panel in plan["panels"])
    changed = sum(panel["changed"] for panel in plan["panels"])
    safe = sum(panel["safe"] for panel in plan["panels"])
    report = [
        "# P4 · локальное воспроизведение",
        "",
        f"Полная серия: {'да' if metrics['complete'] else 'нет'}. Один проект, семейств: {len(plan['panels'])}.",
        f"Переходы с обнаруживаемым расхождением: {changed}, безвредные: {safe}. "
        f"Исключено до назначения после отрицательной проверки: {initial + excluded} состояний "
        f"(начальных {initial}, последующих {excluded}).",
        "Проверка: совпадает ли сигнал выбранного среза с полным набором в отдельном процессе. "
        "Судья использует тот же тестовый код. Это не независимый автор, не сдача исправления и не агент.",
        "",
        "| Режим | Совпало / назначено | Пропуски дефекта | Отказы | Процессы | p50 / p95, мс |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key, row in totals.items():
        times = "—" if row["p50_ns"] is None else f"{row['p50_ns']/1e6:.1f} / {row['p95_ns']/1e6:.1f}"
        report.append(f"| {key} | {row['agreed']}/{row['assigned']} | {row['missed_defects']} | "
                      f"{row['refused']} | {row['node_calls']} | {times} |")
    for key, pair in examples.items():
        label = "выигрыша" if key == "wins" else "проигрыша"
        report.append(f"\nПример {label} N1 в журналах: {pair['S0']} / {pair['N1']}.")
    report += [
        "", f"N1 − S0: {delta:+.2f} п.п. Выигрыши / потери / ничьи: "
        f"{pairs['wins']} / {pairs['losses']} / {pairs['ties']}. Неполные пары: {pairs['incomplete']}.",
        f"Подготовка одна на обе ветви: {plan['preparation_ns']/1e9:.2f} с. Время операций включает судью.",
        f"Токены, цена и очередь: null, покрытие 0/{len(jobs)}. Локальные процессы без модели и тарифа. "
        "Оператор не выполнял задания. Обязательных отказов и проверок устаревания нет.",
        "Нельзя переносить одиночную серию на другие проекты или выводить из неё экономию.",
        "", "Пересчёт: `python -B -X utf8 -m experiments.cn_local_pilot recount OUT`.",
    ]
    (out / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8", newline="\n")
    return metrics
