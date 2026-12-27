"""Descriptive paired pilot estimates. One registered comparison per invocation."""
import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
from statistics import fmean

KEY = ("family", "event", "repeat")
EXTRA = {"candidate", "control", "candidate_critical", "control_critical"}


def unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate JSON field {key}")
        out[key] = value
    return out


def read(path, observed):
    data = {}
    with Path(path).open(encoding="utf-8-sig") as src:
        for i, line in enumerate(src, 1):
            row = json.loads(line, object_pairs_hook=unique)
            expected = set(KEY) | (EXTRA if observed else set())
            if not isinstance(row, dict) or set(row) != expected:
                raise ValueError(f"{path}:{i} wrong fields")
            key = tuple(row[k] for k in KEY)
            if any(type(x) is not str or not x or x.strip() != x for x in key):
                raise ValueError(f"{path}:{i} IDs must be nonempty strings")
            if key in data:
                raise ValueError(f"{path}:{i} duplicate {key}")
            data[key] = row
    if not data:
        raise ValueError("empty input")
    return data


def aggregate(track, plan, observations):
    if track not in ("A", "B", "C"):
        raise ValueError("unknown track")
    keys = read(plan, False)
    rows = read(observations, True)
    if keys.keys() != rows.keys():
        raise ValueError(f"planned and observed IDs differ: {len(keys.keys()-rows.keys())} missing, "
                         f"{len(rows.keys()-keys.keys())} unexpected")
    events = defaultdict(list)
    critical = {"candidate": 0, "control": 0}
    for key, row in sorted(rows.items()):
        for side in critical:
            flag = row[side+"_critical"]
            if type(flag) is not bool:
                raise ValueError(f"{key} critical flag must be boolean")
            critical[side] += int(flag)
        candidate, control = row["candidate"], row["control"]
        if track == "B":
            if any(type(x) not in (int, float) or not isfinite(x) or x <= 0
                   for x in (candidate, control)):
                raise ValueError(f"{key} positive measured times required")
            effect = 1 - candidate / control
            if not isfinite(effect):
                raise ValueError(f"{key} invalid time ratio")
        else:
            if any(type(x) is not int or x not in (0, 1) for x in (candidate, control)):
                raise ValueError(f"{key} use integer 0 or 1 for both outcomes")
            effect = candidate - control
        events[key[:2]].append(effect)
    by_family = defaultdict(list)
    for (family, _), vals in events.items():
        by_family[family].append(fmean(vals))
    effects = {k: fmean(v) for k, v in by_family.items()}
    leave_out = {k: fmean(v for j, v in effects.items() if j != k) if len(effects)>1 else None
                 for k in effects}
    return dict(track=track, scope="descriptive_only", pairs=len(rows), events=len(events),
                families=len(effects), critical_pairs=critical, per_family=effects,
                unit="fraction_saved" if track=="B" else "success_rate_difference",
                macro=fmean(effects.values()), omit_family=leave_out,
                winning_families=sum(v>0 for v in effects.values()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("track", choices=("A","B","C"))
    cli.add_argument("plan", type=Path)
    cli.add_argument("observations", type=Path)
    args = cli.parse_args()
    try:
        print(json.dumps(aggregate(args.track, args.plan, args.observations), indent=2, allow_nan=False))
    except (ValueError, OSError, OverflowError) as exc:
        cli.error(str(exc))
