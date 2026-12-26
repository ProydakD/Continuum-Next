"""Автономная сверка открытой части Transfer6 без закрытого корпуса IV и очереди."""
import hashlib
from importlib import import_module
import json


SNAPSHOT = "0e44b587916e5986a6b6745df6ce987797a7302303a7c8f5bffa126108f38714"
ROWS = "801a7ed5da75f32054d18d48089fb71dd23316828b0333b5596ddc87a69e57a0"


def main():
    replay = import_module("artifacts.continuum3-v6.roles.replay.replay")
    snapshot = replay.A / "snapshot.json"
    replay.eq(snapshot, "sha256", SNAPSHOT, replay.sha(snapshot))
    frozen = replay.load(snapshot)
    prefixes = ("analysis/", "roles/stats/", "roles/provenance/", "roles/performance/",
                "roles/migrations/", "roles/retrieval/", "roles/adviser/")
    selected = {k: v for k, v in frozen["files"].items() if k.startswith(prefixes)}
    replay.verify_snapshot(selected)
    replay.INPUTS.update(selected)
    try:
        families = list(replay.lines(replay.ROLES / "stats/families.jsonl"))
        estimates = {}
        rows = []
        for series in ("I", "II", "III", "V"):
            folder, pairs, _ = replay.replay_study(series)
            if series != "II":
                replay.verify_families(pairs, families, series)
            estimates[series] = replay.estimates(series, pairs)
            replay.compare_export(folder, series, pairs)
            rows.extend(pairs)
        replay.adviser(replay.ROLES / "adviser")
        source = replay.load(replay.A / "analysis/analysis.json")
        results = {s: replay.compare_analysis(metrics, source, s) for s, metrics in estimates.items()}
        replay.eq(snapshot, "row count", 36, len(rows))
        payload = b"".join(replay.encode(row) + b"\n" for row in rows)
        replay.eq(snapshot, "rows", ROWS, hashlib.sha256(payload).hexdigest())
        replay.verify_snapshot(selected)
    finally:
        replay.INPUTS.clear()
    print(json.dumps(dict(files=len(selected), rows=len(rows), rows_sha256=ROWS, results=results,
                          VI="local_controls_only", excluded=["IV", "queue", "live", "final"])))


if __name__ == "__main__":
    main()
