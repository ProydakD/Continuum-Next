"""Проверка уже закрытых I, III, IV и V независимо от текущего состояния очереди II."""
import sys
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from itertools import repeat


def main():
    directory = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(directory / "src"))
    from experiments.continuum3_v4 import suite, analysis, adaptation, trajectory_analysis, transfer_report
    from experiments.continuum3_v4.design import ENDPOINTS
    from experiments.continuum3_v4.evidence import save, read, require, digest
    root, vault = directory / "run", directory / "vault"
    index, plan = suite.load(root, vault)
    require(plan["phase"] == "final", "not the fixed series")
    out = directory / "local-results"
    out.mkdir()
    entries = [r for r in index["projects"] if r["direction"] != "II"]
    with ProcessPoolExecutor(max_workers=7) as workers:
        proofs = list(workers.map(suite._recheck, repeat(root), repeat(vault), entries))
    hashes = dict(zip([r["project"] for r in entries], proofs, strict=True))
    require(len(hashes) == 856, "coverage")
    save(out / "proofs.json", dict(assignments=digest(index), trials=hashes))
    paths = {d: [suite.location(root, r) for r in entries if r["direction"] == d]
             for d in ("I", "III", "IV", "V")}
    series = {d: [read(location / "result.json") for location in rows] for d, rows in paths.items()}
    save(out / "resources.json", analysis._resources(paths))
    measures = {}
    for key, (d, arm, base, measure, threshold, sd) in ENDPOINTS.items():
        if d != "II":
            measures[key] = analysis.paired(series[d], arm, base, measure, block=8 if d == "IV" else 1)
    save(out / "measures.json", measures)
    analysis._synthesis(series["I"], paths["I"], [e["family"] for e in entries if e["direction"] == "I"], out)
    trajectory_analysis.aggregate(paths["III"], out / "III")
    adaptation.aggregate(paths["IV"], out / "IV")
    transfer_report.aggregate(paths["V"], out / "V")
    print("verified archived records:", {d: len(v) for d, v in paths.items()}, "queue II not opened")


if __name__ == "__main__":
    main()
