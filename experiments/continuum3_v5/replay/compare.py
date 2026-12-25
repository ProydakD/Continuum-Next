"""Эталонные таблицы читаются после независимого расчёта, только для сверки."""

from collections import Counter, defaultdict
from decimal import Decimal
from math import isclose

from .io import keyed, keys, read, require, rows, same
from .receipts import MODELS


def close(got, expected, *where):
    if isinstance(expected, (list, tuple)):
        same(len(got), len(expected), *where)
        for i, (a, b) in enumerate(zip(got, expected)):
            close(a, b, *where, i)
    elif isinstance(expected, float):
        if not isclose(got, expected, abs_tol=1e-10, rel_tol=0):
            same(got, expected, *where)
    else:
        same(got, expected, *where)


def check_boot(got, table, *where):
    close(got["seeds"], table["seeds"], *where)
    close(got["envelope"], table["envelope"], *where, "envelope")
    last = table["attempts"][-1]
    same(got["draws"], last["draws_per_seed"], *where, "draws")
    close(got["intervals"], last["intervals"], *where, "tails")


def check_analysis(name, table, estimates):
    keys(estimates, table["metrics"], name)
    for metric, got in estimates.items():
        expected = table["metrics"][metric]
        where = name, metric
        close(got["weight"], table["weight_per_cluster"], *where)
        for k in ("interval", "effect", "tail"):
            close(got[k], expected[k], *where, k)
        same(got["units"], expected["n_clusters"], *where)
        if "missing_extremes" in expected:
            close(got["sensitivity"], expected["missing_extremes"], *where, "sensitivity")
        check_boot(got["bootstrap"], expected["bootstrap"], *where)
        for tag in "ab":
            for k, field in [("", "mean_of_clusters"), ("_sum", "raw_sum"), ("_done", "completed"),
                             ("_completion", "cluster_mean_completion"), ("_conditional", "raw_accuracy_if_completed")]:
                close(got[tag + k], expected[tag][field], *where, tag, field)
            same(got["n"], expected[tag]["assigned"], *where, tag, "n")


def panel_path(name):
    if name.startswith("III-"):
        return "checks/III/" + name.removeprefix("III-check-") + ".jsonl"
    if name.startswith("VI-"):
        _, split, role = name.split("-")
        return f"checks/VI/{split}/{role}.jsonl"
    return f"{'runs' if name == 'V' else 'tables'}/{name}/stats.jsonl"


def check_rows(data, panels):
    count = 0
    for name in sorted(panels):
        by_metric = panels[name]
        path = panel_path(name)
        index = keyed(rows(data / path), "metric", "project")
        for metric, units in by_metric.items():
            for project, actual in sorted(units.items()):
                require((metric, project) in index, path, metric, project, "missing")
                reference = index.pop((metric, project))
                for field, value in actual.items():
                    close(value, reference[field], path, metric, project, field)
                count += 1
        keys(index, [], path)
    return count


def check_slices(data, extra):
    n = 0
    for study, entries in extra.items():
        table = read(data / f"tables/descriptive/{study}.json")
        if study == "IV":
            table = table["rates"]
        if study == "V":
            table = table["profiles"]
        if study in ("I", "II"):
            flat = {}
            for outer, group in table.items():
                for inner, vals in group.items():
                    flat[f"{inner}/{outer}" if study == "I" else f"{outer}/{inner}"] = vals
            table = flat
        keys(entries, table, study)
        for label, item in entries.items():
            for key, value in item.items():
                if key == "bootstrap_sensitivity_only":
                    check_boot(value, table[label][key], study, label)
                else:
                    close(value, table[label][key], study, label, key)
            n += 1
    return n


def check_costs(data, api):
    account = read(data / "runs/api/accounting.json")
    same(account["registered_dispatches"], api["registered"], "dispatches")
    same(account["unique_receipts"], api["received"], "receipts")
    for role, model in MODELS.items():
        total = api["costs"][model + "/ALL"]
        same(total["responses"], account["received"][model], model, "responses")
        same(Decimal(total["usd"]), Decimal(account["usd"][model]), model, "total USD")
        for group, costs in account["groups"].items():
            part = api["costs"][model + "/" + group]
            same(Decimal(part["usd"]), Decimal(costs["usd"][role]), group, role)
            for k in ("input", "output", "cached", "reasoning", "cache_write"):
                value = part["write_12h"] + part["write_30m"] if k == "cache_write" else part[k]
                same(value, costs["tokens"][role + "/" + k], group, role, k)


def check_observations(data, details):
    check_costs(data, details["api"])
    pilot = read(data / "tables/descriptive/III.json")
    for name, row in details["III"]["totals"].items():
        target = pilot[name.replace("/", ":")]
        for k, field in [("pairs_n", "n"), ("pairs_success", "correct"), ("pairs_completed", "valid"),
                         ("valid", "mirror_dispatched"), ("false_confidence", "mirror_false_confidence"),
                         ("supported", "mirror_supported"), ("required_refusal", "mirror_required_refusal"),
                         ("refusal", "mirror_refusal")]:
            same(row.get(k, 0), target[field], name, field)
        for k in ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens", "visible_output_tokens", "usd"):
            same(Decimal(row[k]), Decimal(target[k]), name, k)
        same(Decimal(row["elapsed_us"]), Decimal(target["elapsed_s"]) * 1000000, name, "elapsed")
    scope = read(data / "tables/I/arms.json")
    for arm, expected in scope.items():
        row = details["I"]["totals"]["main/" + arm]
        for k, field in [("n", "n"), ("cost", "penalty"), ("proved", "proof"), ("first_right", "first_fresh"),
                         ("excess", "excess"), ("forbidden", "blocked")]:
            same(row[k], expected[field], arm, field)
    table = read(data / "tables/II/tables.json")
    breakdown = defaultdict(Counter)
    for label, group in details["II"]["totals"].items():
        variant, kind, _, access, arm = label.split("/")
        for section in ("all", variant, "/".join([variant, kind, access])):
            breakdown[section, arm].update(group)
    for (section, arm), group in breakdown.items():
        reference = table[section][arm]
        for k, field in [("n", "n"), ("success", "solved"), ("paid", "probes"), ("cost", "cost"),
                         ("solvable", "solvable"), ("wrong", "error"), ("unsupported", "unsupported"),
                         ("false_charge", "false_charge"), ("localized", "localized")]:
            same(group[k], reference[field], section, arm, field)
    matrix = details["IV"]["matrix"].copy()
    for ref in rows(data / "tables/IV/matrix.jsonl"):
        label = f"{ref['signal_kind']}/{int(ref['changed'])}/{int(ref['value_changed'])}/{ref['branch']}"
        for k, value in matrix.pop(label).items():
            same(value, ref["proved" if k == "success" else k], label, k)
    keys(matrix, [], "IV matrix")


def compare(data, panels, results, extra, details):
    matched = check_rows(data, panels)
    analysis = data / "tables/analysis"
    keys(results, {p.stem for p in analysis.glob("*.json")}, "analysis")
    for name, estimates in sorted(results.items()):
        check_analysis(name, read(analysis / f"{name}.json"), estimates)
    subgroups = check_slices(data, extra)
    check_observations(data, details)
    return dict(paired_rows=matched, analysis_tables=len(results), estimated_intervals=sum(map(len, results.values())),
                descriptive_intervals=subgroups, first_difference=None, absolute_tolerance=1e-10)
