"""Только после независимого решения. Не передаёт эталоны проверяемому коду."""
import gzip
import json
from pathlib import Path
import sys

from audit import HERE, PROJECT, sha, save, utc


def load(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def score(folder, gold, label, author=None, paths=None):
    raw = load(folder / "observations.json")["rows"]
    digest = sha((folder / "observations.json").read_bytes())
    traces = {}
    if author:
        published = load(author / "panel.json")["rows"]
        assert len(published) == len(gold)
        traces = {(x["case"], x["client"]): x for x in published}
        assert set(traces) == set(gold)
    results = {}
    for arm in sorted(set(r["arm"] for r in raw)):
        mismatches, bad_trace = [], []
        rows = [r for r in raw if r["arm"] == arm]
        assert len(rows) == len(gold) and {(r["case"], r["client"]) for r in rows} == set(gold)
        counts = dict(allowed=0, denied=0, extra_blocks=0, unsafe=0, errors=0)
        cache = {}
        for row in rows:
            case, client = k = row["case"], row["client"]
            if row.get("error"):
                counts["errors"] += 1
                mismatches.append(k)
                continue
            if case not in cache:
                cache[case] = load(folder / f"{arm}-{case}.json.gz")
            writer = cache[case]["writer"]["stdout"]
            reader = cache[case]["readers"][client]["stdout"]
            if not writer.get("manual") and paths:
                projection = writer["preview"]["groups"][client]["analysis"]["projection"]
                assert projection["property"] == paths[k], k
            permit = row["recorded"]
            target = gold[k]
            if permit:
                counts["allowed"] += 1
                legit = (row["action"] == "use" and not row["refused"] and
                         row["rev"] == [3, 4, 5] and row["completion"] == "verified")
            else:
                counts["denied"] += 1
                legit = (row["action"] == "recheck" and row["failure_atomic"] and
                         row["rev"] == [3, 4, 4] and row["refused"] ==
                         "source changed; review impact before accepting conclusions")
            if permit != target:
                counts["unsafe" if permit else "extra_blocks"] += 1
            if (not legit or permit != target or not row["historical_same"] or not row["top"]
                    or row["before"] != "use" or row["next_top"] is False):
                mismatches.append(k)
            if traces:
                record = traces[k]
                trace = load(author / record["trace"])
                report = writer["preview"]
                link = report["groups"][client]
                def signal(obj):
                    return next(x for x in obj["signals"] if x["source"] == link["source"])
                ok = {
                    "label": all(record[field] == trace[field] for field in
                                 ("action", "case", "client", "finish", "recorded", "reason")),
                    "signal": signal(reader) == trace["source"] and signal(report) == trace["original"],
                    "edge": link == trace["dependency"] and trace["module"] == row["query"],
                    "read": trace["card"]["claims"] == reader["first"]["matches"][0]["claims"],
                    "action": row["action"] == record["action"] and record["recorded"] == permit,
                    "cause": record["reason"] == (row["refused"] or "verified"),
                    "finish": record["finish"] == ("accepted" if permit else "blocked_basis"),
                    "persisted": all(trace["after"].get(f) == reader["after"].get(f)
                                     for f in ("completion", "status", "conclusions", "revision")),
                    "atomic": permit or trace["before"] == trace["after"],
                    "identity": trace["before"]["id"] == trace["after"]["id"] == trace["card"]["task_id"]
                                == trace["step"]["task"]["task_id"],
                    "step": all(trace["step"][f] == reader["handover"][f] for f in ("decisions", "warnings")),
                    "hash": signal(reader)["file_sha256"] == sha((PROJECT / ".work/cn-next/panel/changes"
                                                                 / (case + ".json")).read_bytes()),
                }
                if not all(ok.values()):
                    bad_trace.append([k, [key for key, v in ok.items() if not v]])
        results[arm] = dict(total=len(rows), correct=len(rows)-len(mismatches), counts=counts,
                            disagreements=mismatches, author_trace_disagreements=bad_trace if traces else None)
    print(results)
    save(folder / "comparison.json", dict(utc=utc(), label=label, observations_sha256=digest, results=results))


if __name__ == "__main__":
    folder = HERE / sys.argv[1]
    authority = Path(sys.argv[2])
    if authority.name.endswith("-panel"):
        oracle = load(PROJECT / ".work/cn-next/reference/oracle.json")
        verdict = {(name, client): client not in change["blocked"]
                   for name, change in oracle["cases"].items() for client in oracle["clients"]}
        score(folder, verdict, "open", author=authority)
    else:
        judge = load(authority / "judge/truth.json")["rows"]
        verdict = {(r["case"], r["client"]): r["guaranteed"] for r in judge}
        assert len(verdict) == len(judge)
        expected = {(r["case"], r["client"]): r["pointer"].split(".") for r in judge}
        score(folder, verdict, authority.name, paths=expected)
