"""Локальный проверяющий. Нет сети, импорта исходного анализатора или повторного исполнения."""

import argparse
from pathlib import Path

from . import receipts
from .evidence import evidence
from .io import SEAL, digest, read, save, verify_files, verify_seal
from .panels import analysis, open_panels, synthetic_panels
from .pilot import pilot
from .synthetic import applicability, routing
from .timings import timings
from .transfer import development, journey


def compute(data, experiments, raw, output):
    packet = verify_seal(data)
    studies = read(data / "prereg.json")["studies"]
    panels, details, extra = {}, {}, {}
    for study, calculate in (("I", applicability), ("II", evidence), ("IV", routing), ("V", timings)):
        print("read", study, flush=True)
        units, report = calculate(data, raw, packet)
        panels[study], extra[study] = synthetic_panels(study, units, report, studies[study])
        details[study] = report
        print("panel", study, digest(panels[study]), flush=True)
    plans, calls, costs = receipts.load(data, experiments)
    details["api"] = dict(registered=len(plans), received=len(calls), costs=costs,
                          unsent=receipts.unsent(data, plans))
    rates = read(experiments / "transport/standard-2026-12-25.json")
    details["tamper"] = receipts.negative_controls(plans, calls, rates)
    pilots, details["III"] = pilot(data, plans, calls)
    vi, details["VI"] = development(data, plans, calls)
    details["journey"] = journey(data, calls)
    panels.update(open_panels(pilots, vi))
    results = analysis(panels)
    for name, obj in (("analysis", results), ("descriptive", extra), ("observations", details)):
        save(output / (name + ".json"), obj)
    print("Computed independent estimates. Comparing frozen tables.", flush=True)
    from .compare import compare
    report = compare(data, panels, results, extra, details)
    report.update(seal=SEAL, published=verify_files(data, packet), projects_sha256=digest(panels))
    save(output / "comparison.json", report)
    print(report, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("artifacts/continuum3-v5"))
    parser.add_argument("--experiments", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--raw", type=Path, required=True, help="directory with I.jsonl, II.jsonl, IV.jsonl")
    parser.add_argument("--output", type=Path, required=True, help="new directory")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    compute(args.data, args.experiments, args.raw, args.output)


if __name__ == "__main__":
    main()
