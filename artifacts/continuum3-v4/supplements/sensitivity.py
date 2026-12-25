"""Описательные проверки после фиксации: интервалы IV, V и диагностика оформления V."""
import csv
from collections import defaultdict
import json
from pathlib import Path
import sys
import numpy as np


def load(path):
    return json.loads(path.read_bytes())


def quantile(values):
    return np.quantile(values, [.025, .975], method="linear").tolist()


def paired(arm, reference, block):
    x, y = np.array(arm), np.array(reference)
    delta = (x - y) * 100
    groups = delta.reshape(-1, block).mean(axis=1)
    rng = np.random.default_rng(27705411)
    idx = rng.integers(len(groups), size=(10000, len(groups)))
    return dict(n=len(arm), blocks=len(groups), adapt_or_full=float(x.mean()), control=float(y.mean()),
                wins=int(sum(delta > 0)), losses=int(sum(delta < 0)), ties=int(sum(delta == 0)),
                pp=float(delta.mean()), marginal_bootstrap95_pp=quantile(groups[idx].mean(axis=1)))


def adaptation(inputs):
    rows = {}
    with (inputs / "IV/adaptation-cells.csv").open("r", encoding="utf-8", newline="") as src:
        for record in csv.DictReader(src):
            key = record["project"], record["branch"], record["cell"], int(record["area"])
            if key in rows:
                raise ValueError("duplicate cell")
            rows[key] = int(record["window_solved"]), int(record["window_eligible"])
    projects = list(dict.fromkeys(k[0] for k in rows))
    if len(rows) != len(projects) * 4 * 8 * 2 or len(projects) != 384:
        raise ValueError("IV cell coverage")
    values = {}
    for group in [format(x, "03b") for x in range(8)] + ["changed", "other_area"]:
        area = int(group == "other_area")
        cells = [format(x, "03b") for x in range(1, 8)] if group == "changed" else ["000" if area else group]
        def rates(branch):
            joined = []
            for p in projects:
                fraction = []
                for cell in cells:
                    a, n = rows[p, branch, cell, area]
                    if n < 1:
                        raise ValueError("IV denominator")
                    if area and any(rows[p, branch, format(i, "03b"), area] != (a, n) for i in range(8)):
                        raise ValueError("stable area changed")
                    fraction.append(a / n)
                joined.append(sum(fraction) / len(fraction))
            return joined
        values[group] = {base: paired(rates("ADAPT"), rates(base), 8)
                         for base in ("WINDOW32", "KEEP", "RESET")}
    return values


def ports(task):
    rows = sorted(task["rows"], key=lambda row: row["span"])
    weights = (4, 3, 2) if rows[0]["left"] > rows[1]["right"] else (3, 1, 2)
    if task["family"] != "batch":
        raise ValueError("not a final batch")
    values = []
    for law in range(8):
        result = 0
        for bit, weight, row in zip(format(law, "03b"), weights, rows, strict=True):
            left, right = row["left"], row["right"]
            outcomes = ([max(left, right), left + right] if task["mechanism"] == "merge"
                        else [left, right])
            result += weight * outcomes[int(bit)]
        values.append(result % 5)
    return values


def leave_project_out(truth, groups):
    # Все 4 выбора проекта исключаются одновременно. Из набора значений 0..4
    # np.argmax берёт первое при равенстве, как зарегистрированный классификатор.
    hits = np.zeros(len(truth), dtype=int)
    lookup = np.eye(5, dtype=np.int16)
    for indices in groups:
        data = lookup[truth[:, indices]]
        counts = data.sum(axis=1)
        projects = np.array(indices) // 4
        for j, index in enumerate(indices):
            rest = counts - data[:, projects == projects[j], :].sum(axis=1)
            if np.any(rest.sum(axis=1) == 0):
                raise ValueError("unexpected singleton feature group")
            hits += np.argmax(rest, axis=1) == truth[:, index]
    return hits


def transfer(root):
    groups, successes = defaultdict(list), defaultdict(list)
    truth, routing, law = [], [], []
    for i in range(320):
        folder = root / "trials/V" / str(i)
        result = load(folder / "result.json")
        for arm, row in result["branches"].items():
            successes[arm].append(row["solved"])
        info = result["details"]
        law.append(int(info["source_rule"], 2))
        tasks = {}
        with (folder / "transfer.jsonl").open("rb") as src:
            for line in src:
                row = json.loads(line)
                if row["branch"] == "FULL" and row["event"] == "input":
                    tasks[row["task"]] = row["payload"]["variant"]
        if len(info["metadata_probes"]) != 4:
            raise ValueError("V unexpected arity")
        for item in info["metadata_probes"]:
            target = tasks[item["task"]]
            groups[item["features"]].append(len(truth))
            routing.append(ports(target))
            truth.append(item["port"])
    routing = np.array(routing)
    def lookup(laws):
        return routing[np.arange(len(truth)), np.repeat(laws, 4, axis=-1)]
    if not np.array_equal(lookup(np.array(law)), truth):
        raise ValueError("V observed ports")
    args = list(groups.values())
    observed = int(leave_project_out(np.array([truth]), args)[0])
    # Диагностика, не новая выборка. Фиксируем реальные местные входы и группы.
    # Меняем только закон источника 1 раз на проект, не отдельно для каждой пробы.
    rng = np.random.default_rng(27705412)
    null = []
    for _ in range(20):
        draws = rng.integers(8, size=(500, len(law)))
        null.extend(leave_project_out(lookup(draws), args))
    diagnostics = dict(groups=len(groups), n_projects=len(law), tasks=len(truth), observed=observed,
                       conditional_reference="one uniform 3-bit law/project, leave-project-out refit",
                       draws=len(null), seed=27705412, median_hits=float(np.median(null)),
                       range95_hits=quantile(null), at_least_observed=int(sum(v >= observed for v in null)))
    return dict(metadata=diagnostics, contrasts={k: paired(successes["FULL"], successes[k], 1)
                                                for k in ("DONOR", "EMPTY", "INDEX", "RULES", "NEAREST")})


if __name__ == "__main__":
    print(json.dumps({"scope": "descriptive only; no new gates; use registered intervals for primary claims",
                      "IV": adaptation(Path(sys.argv[2])), "V": transfer(Path(sys.argv[1]))},
                     sort_keys=True, allow_nan=False, separators=(",", ":")))
