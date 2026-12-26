"""Автономный расчёт по парам --roster/--rows. Без пар — сценарии планирования."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import sys
import time

import numpy as np

from .intervals import RANKS, REPLICATES, SEEDS, TAIL
from .panels import analyze, parse, screen_families, validate
from .power import TRIALS, design, from_pilots


def save(path, result):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        f.write("\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_inputs(rosters, exports):
    studies, pairs, missing, violations, sources = {}, {}, [], [], []
    for roster_path, rows_path in zip(rosters, exports, strict=True):
        roster_raw, rows_raw = roster_path.read_bytes(), rows_path.read_bytes()
        roster = parse(roster_raw.decode("utf-8"))
        rows = [parse(line) for line in rows_raw.decode("utf-8").splitlines()]
        seen, absent, vetoes = validate(roster, rows)
        if studies.keys() & roster.keys():
            raise ValueError("серия повторяется в нескольких экспортах")
        if {"IV", "VI"} & roster.keys():
            raise ValueError("owner_hold: модельные опыты не начаты, подстановка запрещена")
        sources.append(dict(studies=sorted(roster), roster=hashlib.sha256(roster_raw).hexdigest(),
                            rows=hashlib.sha256(rows_raw).hexdigest()))
        studies.update(roster)
        pairs.update(seen)
        missing.extend(absent)
        violations.extend(vetoes)
    return studies, pairs, sorted(missing), sorted(violations), sources


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--roster", action="append", type=Path, default=[])
    parser.add_argument("--rows", action="append", type=Path, default=[])
    parser.add_argument("--families", type=Path, help="открытый реестр семейств для check")
    args = parser.parse_args(argv)
    if len(args.rows) != len(args.roster):
        parser.error("требуется полная пара --roster и --rows для каждого экспорта")
    start = datetime.now(timezone.utc)
    clock, cpu = time.perf_counter(), time.process_time()
    try:
        args.out.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        parser.error(str(exc))
    run = dict(protocol="continuum.transfer/6", python=platform.python_version(), numpy=np.__version__,
               start_utc=start.isoformat(), external_calls=0, api_usd=0, mode="pilot" if args.roster else "design",
               code={f.name: digest(f) for f in Path(__file__).parent.glob("*.py")})
    try:
        roster, seen, missing, violations, sources = load_inputs(args.roster, args.rows)
        run["inputs"] = sources
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            analysis = analyze(roster, seen, missing, violations)
            if args.families:
                if not roster:
                    raise ValueError("--families требует --roster и --rows")
                body = args.families.read_bytes()
                run["families_sha256"] = hashlib.sha256(body).hexdigest()
                records = [parse(line) for line in body.decode("utf-8").splitlines()]
                if not records or not all(isinstance(r, dict) and {"series", "project", "split"} <= r.keys()
                                          for r in records):
                    raise ValueError("неверный список семейств")
                screen = screen_families(roster, records)
                analysis["family_screen"] = screen
                for study, audit in screen.items():
                    if audit["status"] == "review_required":
                        item = analysis["studies"][study]
                        if item["status"] != "veto":
                            item["status"] = "blocked"
                        item["reasons"].append("family_review_required")
            power = (dict(pilot_profiles=from_pilots(roster, seen, analysis["studies"]),
                          simulations_per_scenario=TRIALS) if roster else design())
        analysis.update(family_size=12, tail=TAIL, seeds=SEEDS, replicates_per_seed=REPLICATES,
                        one_based_ranks=RANKS)
        save(args.out / "analysis.json", analysis)
        save(args.out / "power.json", power)
        run["outputs"] = {name: digest(args.out / name) for name in ("analysis.json", "power.json")}
        failed = any(r["status"] in ("blocked", "veto") for r in analysis["studies"].values())
        run["exit_code"] = 1 if failed else 0
    except (OSError, ValueError, ArithmeticError) as exc:
        run.update(exit_code=2, error=str(exc))
        print(str(exc), file=sys.stderr)
    run.update(wall_seconds=time.perf_counter() - clock, cpu_seconds=time.process_time() - cpu,
               end_utc=datetime.now(timezone.utc).isoformat())
    save(args.out / "run.json", run)
    print(json.dumps(run, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    return run["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
