"""Парные агрегаты: ровно одна строка на независимую единицу и показатель."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

PRIMARY_MODEL = "gpt-6.3-astra"
REPLICATION_MODEL = "gpt-6.2-sol"
GOALS = {"I": 0.03, "II": 0.05, "III": 0.05, "IV": 0.05, "V": 0.15, "VI": 0.05}
GOALS.update({f"{study}_guard": -0.02 for study in ("I", "II", "III", "IV")})
CONTRASTS = {
    "III": ("ADAPTIVE", "TXT"),
    "III_guard": ("ADAPTIVE", "ONE"),
    "V": ("FULL", "SQL"),
    "VI": ("FULL", "SQL"),
}


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate key: {key}")
        result[key] = value
    return result


def _check(condition: bool, message: str):
    if not condition:
        raise ValueError(message)


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _side(row: dict, key: str):
    n, metric = row["n"], row["metric"]
    value = row.get(key)
    total = row.get(f"{key}_sum")
    done = row.get(f"{key}_done", n)
    missing = row.get(f"{key}_missing", {})
    _check(type(done) is int and 0 <= done <= n, f"invalid {key}_done")
    _check(isinstance(missing, dict) and all(
        reason.strip() and type(count) is int and count > 0
        for reason, count in missing.items()
    ) and sum(missing.values()) == n - done, f"invalid {key}_missing")
    _check(row.get("sent", True) or not done, "completion without dispatch")
    if f"{key}_completion" in row:
        completion = row[f"{key}_completion"]
        _check(_number(completion) and 0 <= completion <= 1, "invalid weighted completion")
        _check((completion == 0) == (done == 0) and (completion == 1) == (done == n),
               "weighted completion inconsistent with count")
    if metric == "V" and done < n:
        _check(value is None and total is None, "no time imputation")
        return
    _check(_number(value) and _number(total), f"nonfinite {key}")
    if metric == "V":
        _check(value > 0 and total > 0, "time must be positive")
        return
    if done < n:
        _check(f"{key}_lo" in row and f"{key}_hi" in row, "missing sensitivity bounds")
    low = row.get(f"{key}_lo", value)
    high = row.get(f"{key}_hi", value)
    _check(_number(low) and _number(high) and low <= value <= high, "invalid sensitivity")
    _check(done < n or low == high, "sensitivity on complete data")
    if metric == "I":
        _check(1 <= low and high == value <= 3 and n <= total <= 3 * n, "invalid cost")
    else:
        _check(0 <= low == value and high <= 1, "invalid rate")
        _check(value <= row.get(f"{key}_completion", 1) + 1e-12, "rate exceeds completion")
        _check(int(total) == total and 0 <= total <= done, "invalid numerator")
        _check((total == 0) == (value == 0), "zero inconsistent with numerator")
        _check(total != n or math.isclose(value, 1), "all successes but rate below 1")


def _validate(row: dict):
    required = {"project", "metric", "candidate", "baseline", "a", "b", "n", "a_sum", "b_sum"}
    _check(isinstance(row, dict) and required <= row.keys(), "missing required fields")
    for field in ("project", "metric", "candidate", "baseline"):
        _check(isinstance(row[field], str) and row[field].strip(), f"invalid {field}")
    _check(row["metric"] in GOALS, "unknown metric")
    _check(row["candidate"] != row["baseline"], "identical arms")
    _check(type(row["n"]) is int and row["n"] > 0, "empty denominator")
    _check(type(row.get("sent", True)) is bool, "invalid sent flag")
    if row["metric"].split("_")[0] in ("III", "VI"):
        _check(row.get("model") in (PRIMARY_MODEL, REPLICATION_MODEL), "unknown model")
    else:
        _check(row.get("model") is None and row.get("sent", True), "non-model series")
    for key in ("a", "b"):
        _side(row, key)


@dataclass(frozen=True)
class Series:
    metric: str
    rows: tuple[dict, ...]

    @property
    def pairs(self) -> np.ndarray:
        return np.array([[r["a"], r["b"]] for r in self.rows], dtype=float)

    @property
    def unavailable(self) -> bool:
        return not any(r.get("sent", True) for r in self.rows)

    def range_for(self, key: str) -> np.ndarray:
        return np.array([[r.get(f"{key}_{suffix}", r[key]) for suffix in ("lo", "hi")]
                         for r in self.rows], dtype=float)

    def summary(self, key: str) -> dict:
        tasks = sum(r["n"] for r in self.rows)
        done = sum(r.get(f"{key}_done", r["n"]) for r in self.rows)
        missing = Counter()
        for row in self.rows:
            missing.update(row.get(f"{key}_missing", {}))
        valid = not (self.unavailable or (self.metric == "V" and tasks != done))
        total = sum(r[f"{key}_sum"] for r in self.rows) if valid else None
        weighted_completion = [r.get(f"{key}_completion", r.get(f"{key}_done", r["n"]) / r["n"])
                               for r in self.rows]
        return {
            "arm": self.rows[0]["candidate" if key == "a" else "baseline"],
            "raw_sum": total,
            "assigned": tasks, "completed": done, "completion": done / tasks,
            "cluster_mean_completion": float(np.mean(weighted_completion)),
            "completion_weight_assumed_equal_in_clusters": any(
                f"{key}_completion" not in r and 0 < r.get(f"{key}_done", r["n"]) < r["n"]
                for r in self.rows
            ),
            "raw_per_assigned": total / tasks if valid else None,
            "raw_accuracy_if_completed": (
                total / done if done and self.metric not in ("I", "V") else None
            ),
            "mean_of_clusters": float(np.mean([r[key] for r in self.rows])) if valid else None,
            "missing": dict(sorted(missing.items())),
        }


@dataclass(frozen=True)
class Panel:
    primary: Series
    guard: Series | None
    model: str | None
    descriptive: bool
    source_sha256: str

    @property
    def n(self) -> int:
        return len(self.primary.rows)

    @property
    def metrics(self) -> tuple[Series, ...]:
        return (self.primary, self.guard) if self.guard else (self.primary,)

    @property
    def identity(self) -> dict:
        return {"study": self.primary.metric, "model": self.model,
                "contrasts": {s.metric: [s.rows[0]["candidate"], s.rows[0]["baseline"]]
                              for s in self.metrics}}


def read_panel(path: str | Path, *, expected: int | None = None,
               roster: list[str] | None = None, descriptive: bool = False) -> Panel:
    source = Path(path).read_bytes()
    groups = {}
    models = set()
    for line, text in enumerate(source.decode("utf-8").splitlines(), 1):
        try:
            row = json.loads(text, object_pairs_hook=_unique)
            _validate(row)
            group = groups.setdefault(row["metric"], {})
            _check(row["project"] not in group, "duplicate project")
            group[row["project"]] = row
            models.add(row.get("model"))
        except ValueError as exc:
            raise ValueError(f"line {line}: {exc}") from exc
    _check(len(models) == 1, "empty panel or mixed models")
    model = models.pop()
    studies = {m.split("_")[0] for m in groups}
    _check(len(studies) == 1, "mixed studies")
    study = studies.pop()
    guard = f"{study}_guard"
    required = {study, guard} if guard in GOALS else {study}
    _check(required == groups.keys() or (descriptive and groups.keys() == {study}),
           "incomplete contrast family")
    projects = sorted(groups[study])
    _check(expected is None or expected == len(projects), "unexpected cluster count")
    _check(roster is None or (isinstance(roster, list) and sorted(roster) == projects),
           "roster mismatch")
    series = {}
    for metric, group in groups.items():
        _check(projects == sorted(group), "paired project set mismatch")
        arms = {(r["candidate"], r["baseline"]) for r in group.values()}
        _check(len(arms) == 1, "contrast changed within a series")
        if not descriptive:
            main = groups[study][projects[0]]
            default = (main["candidate"], main["baseline"])
            _check(arms.pop() == CONTRASTS.get(metric, default), "unexpected contrast")
        series[metric] = Series(metric, tuple(group[p] for p in projects))
    return Panel(series[study], series.get(guard), model, descriptive or model == REPLICATION_MODEL,
                 hashlib.sha256(source).hexdigest())
