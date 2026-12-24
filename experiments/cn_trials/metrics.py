"""Автономный пересчёт и отчёт P3 по публичным журналам, без запуска эксперимента."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from .audit import TIMES, VERDICTS, load_trial
from .statistics import contrasts, percentile, project_draws


def _ratio(value, denominator):
    return value / denominator if value is not None and denominator else None


def _total(rows, field):
    values = [row.get(field) for row in rows]
    return None if None in values else sum(values)


def _quality(rows):
    result = {key: sum(r[key] for r in rows) for key in ("observed", "judged", "solvable", "must_refuse",
                                                        "stale_risk", *VERDICTS)}
    result.update(assigned=len(rows), solved_rate=_ratio(result["solved"], result["solvable"]),
                  correct_rate=_ratio(result["correct"], len(rows)),
                  refusal_rate=_ratio(result["refusal_ok"], result["must_refuse"]))
    risk_judged = sum(r["stale_risk"] and r["judged"] for r in rows)
    result["risk_judged"] = risk_judged
    result["stale_at_risk"] = sum(r["stale_used"] and r["stale_risk"] for r in rows)
    result["stale_rate"] = (_ratio(result["stale_at_risk"], risk_judged)
                            if risk_judged == result["stale_risk"] else None)
    return result


def _summary(rows, prepare):
    result = _quality(rows)
    n = len(rows)
    solved = result["solved"] if result["judged"] == n else None
    result["failures"] = dict(Counter(r["failure"] for r in rows if r["failure"]))
    counters = ("tool_calls", "planner_calls", "replans", "repeats", "timeouts", "simulated_cost", "simulated_seconds")
    result["counts"] = {key: _total(rows, key) for key in counters}
    result["recommended"] = sum(bool(r.get("recommended")) for r in rows)
    result["submitted"] = sum(bool(r.get("submitted")) for r in rows)
    result["refused_solvable"] = sum(r["solvable"] and r.get("action") == "refuse" for r in rows)
    # Вложенные интервалы показаны отдельно. Ни один не прибавляется к elapsed_ns.
    times = {key: _total(rows, key) for key in (*TIMES, "planner_ns", "fixed_ns")}
    times.update(prepare_ns=prepare, measured=result["observed"],
                 observed_ns=sum(r["elapsed_ns"] for r in rows if r["observed"]))
    complete = result["observed"] == n
    cumulative = prepare + times["elapsed_ns"] if complete else None
    durations = sorted(r["elapsed_ns"] for r in rows) if complete else []
    times.update(cumulative_ns=cumulative, per_assignment_ns=_ratio(cumulative, n),
                 per_solved_ns=_ratio(cumulative, solved),
                 p50_ns=percentile(durations, .50) if durations else None,
                 p95_ns=percentile(durations, .95) if durations else None,
                 reason=None if complete else "missing_trial")
    result["time"] = times
    reasons = sorted({r["counter_reason"] for r in rows if r["observed"]})
    result["billing"] = dict(input_tokens=None, output_tokens=None, cache_tokens=None, tokens=None, cost=None,
                             tokens_per_assignment=None, tokens_per_solved=None,
                             cost_per_assignment=None, cost_per_solved=None,
                             measured=0, coverage=0, reason=reasons or ["missing_trial"])
    result["unmeasured"] = dict(wait_ns=None, human_ns=None, measured=0, coverage=0,
                                reason="synchronous program; no separate queue or human participant")
    result["slices"] = {
        key: _quality([r for r in rows if r.get(key)])
        for key in ("conflict_history", "failed_history", "version_changed", "scope_changed", "conditions_changed")
    }
    return result


def _trajectories(arms, projects, horizons):
    """До трёх траекторий потерь N1: сначала решения, затем суммарное время."""
    examples = []
    for project in projects:
        trace = []
        for step in horizons:
            point = {"step": step}
            for name in ("N1", "S0"):
                rows = [r for r in arms[name] if r["project"] == project and r["step"] <= step]
                point[name] = dict(solved=sum(r["solved"] for r in rows), solvable=sum(r["solvable"] for r in rows),
                                   elapsed_ns=_total(rows, "elapsed_ns"))
            trace.append(point)
        a, b = trace[-1]["N1"], trace[-1]["S0"]
        lost = b["solved"] - a["solved"]
        slower = a["elapsed_ns"] - b["elapsed_ns"]
        if lost > 0 or slower > 0:
            examples.append(dict(project=project, lost=lost, slower_ns=slower, trace=trace))
    return sorted(examples, key=lambda x: (x["lost"], x["slower_ns"]), reverse=True)[:3]


def measure(root: Path):
    plan, manifest, rows, audit = load_trial(root)
    prepare = manifest["prepare_ns"]
    draws = project_draws(plan) if audit["complete"] else []
    family = len(plan["histories"]) * (1 + 4 * (len(plan["comparisons"]) - 1))
    horizons = sorted({n for n in (20, 50, 100, plan["steps"]) if n <= plan["steps"]})
    histories = {}
    for history in plan["histories"]:
        arms = {name: [] for name in plan["strategies"]}
        for row in rows:
            if row["history"] == history:
                arms[row["strategy"]].append(row)
        for arm in arms.values():
            arm.sort(key=lambda r: (r["step"], r["project"], r["repeat"]))
        slices = {}
        for horizon in horizons:
            prefix = {name: [r for r in arm if r["step"] <= horizon] for name, arm in arms.items()}
            slices[str(horizon)] = dict(
                arms={name: _summary(arm, prepare) for name, arm in prefix.items()},
                comparisons=contrasts(prefix, plan, prepare, draws, family, terminal=horizon == plan["steps"]))
        losses = _trajectories(arms, plan["projects"], horizons) if audit["complete"] else []
        histories[history] = dict(horizons=slices, loss_trajectories=losses)
    spent = _total(rows, "elapsed_ns")
    return dict(level="synthetic", series=plan["series"], snapshot_hash=plan["snapshot_hash"],
                projects=len(plan["projects"]), steps=plan["steps"], assignments=len(rows),
                primary="own:N1/S0", audit=audit, histories=histories, prepare_ns=prepare,
                run_sum_ns=None if spent is None else prepare + spent,
                bootstrap=dict(unit="project", seed=plan["bootstrap_seed"], draws=len(draws),
                               correction="Bonferroni", family=family, horizon=plan["steps"]))


def _format(value, scale=1):
    return "null" if value is None else f"{value / scale:.3f}"


def _interval(values):
    return "null" if values is None else "[" + "; ".join(map(_format, values)) + "]"


def report(result):
    audit = result["audit"]
    design = result["bootstrap"]
    lines = [f"# P3 · {result['series']} · программный стенд", "",
             f"Проекты: {result['projects']}. Назначения: {result['assignments']}. "
             f"Статус: **{'полная серия' if audit['complete'] else 'НЕПОЛНАЯ СЕРИЯ'}**. "
             f"Потерянные попытки: {len(audit['missing_trials'])}, вердикты: {len(audit['missing_judges'])}.",
             "", f"План: `{audit['plan_hash']}`. Снимок: `{result['snapshot_hash']}`.", "",
             "Первичное сравнение — N1/S0 на собственной истории (own). "
             "Результаты синтетики не доказывают пользу для живого агента. "
             "middle — общий промежуточный снимок, не дополнительное независимое испытание.", "",
             f"Разовая подготовка: {_format(result['prepare_ns'], 1e6)} мс. "
             "В каждом сценарии она учтена один раз с первого шага. "
             "Перцентили относятся к полным попыткам, без общей подготовки. "
             "Токены и денежная цена на успех — null: нет вызовов модели и тарифного счётчика (покрытие 0%).", "",
             f"Конечный шаг: {design['draws']} парных выборок по проектам, seed {design['seed']}. "
             f"Семейство: {design['family']} выводов, Бонферрони. Ранние срезы описательные. "
             "При пропуске либо единственном проекте интервалы не строятся. "
             "Пропуски не дают успеха; при неполном покрытии устаревшие применения показаны как нижняя граница.", ""]
    for name, history in result["histories"].items():
        lines += [f"## {name}", "",
                  "| Шаг | Ветвь | Судья/назначено | Решено | Отказы | Верно | Устарело | Повторы | "
                  "Всего мс | мс/успех | p50/p95 мс |",
                  "|---:|:---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for step, prefix in history["horizons"].items():
            for arm, row in prefix["arms"].items():
                t = row["time"]
                lines.append(f"| {step} | {arm} | {row['judged']}/{row['assigned']} | "
                             f"{row['solved']}/{row['solvable']} | {row['refusal_ok']}/{row['must_refuse']} | "
                             f"{row['correct']}/{row['assigned']} | {row['stale_at_risk']}/{row['stale_risk']} | "
                             f"{json.dumps(row['counts']['repeats'])} | {_format(t['cumulative_ns'], 1e6)} | "
                             f"{_format(t['per_solved_ns'], 1e6)} | "
                             f"{_format(t['p50_ns'], 1e6)}/{_format(t['p95_ns'], 1e6)} |")
        lines += ["", "| Пара | +/−/= на решаемых | Δ п.п. | 95% | Семейный 95% | "
                  "Экономия времени, % | Окупаемость: первая/устойчивая |", "|:---|---:|---:|---:|---:|---:|---:|"]
        comparisons = history["horizons"][str(result["steps"])]["comparisons"]
        for contrast, comparison in comparisons.items():
            if contrast == "interaction":
                continue
            pairs, effect = comparison["solved"], comparison["solved_pp"]
            payback = comparison["payback"]["elapsed_ns"]
            lines.append(f"| {contrast} | {pairs['wins']}/{pairs['losses']}/{pairs['ties']} | "
                         f"{_format(effect['estimate'])} | {_interval(effect['ci95'])} | "
                         f"{_interval(effect['ci_family95'])} | "
                         f"{_format(comparison['saving_pct']['elapsed_ns']['estimate'])} | "
                         f"{payback['first'] or '—'}/{payback['sustained'] or '—'} |")
        interaction = comparisons["interaction"]
        lines += ["", f"Взаимодействие (N1−N0)−(S1−S0): {_format(interaction['estimate'])} п.п.; "
                  f"семейный 95%: {_interval(interaction['ci_family95'])}. Окупаемость токенов: null.", ""]
        for field, label in (("wins", "Выигрыш"), ("losses", "Проигрыш")):
            examples = comparisons["N1/S0"][field]
            if examples:
                example = examples[0]
                lines.append(f"- {label} N1/S0: `{example['candidate']}` / `{example['control']}`.")
        for loss in history["loss_trajectories"]:
            trace = "; ".join(f"{p['step']}: {p['N1']['solved']} против {p['S0']['solved']}, "
                              f"Δ {_format(p['N1']['elapsed_ns'] - p['S0']['elapsed_ns'], 1e6)} мс"
                              for p in loss["trace"])
            lines.append(f"- Потери, `{loss['project']}` (шаг: решено N1 против S0, разница времени): {trace}.")
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        result = measure(args.root)
        content = json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2)
        if args.out:
            with args.out.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(content + "\n")
        else:
            print(content)
        if args.report:
            with args.report.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(report(result))
        return 0 if result["audit"]["complete"] else 2
    except (OSError, EOFError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(f"P3: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
