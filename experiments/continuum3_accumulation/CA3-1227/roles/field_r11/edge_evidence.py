"""Post-hoc descriptive checks of the frozen outcomes. Never change the primary statuses."""
from collections import Counter
import re
from common import HERE, PRIVATE, encode, git, lines, read, save, sha
from bench import verify_lock
from judge import assess


def main():
    verify_lock()
    events = []
    pool = lines("earlier_than_pr")[::-1]
    for entry in lines("selection", HERE):
        if entry["status"]!="prepared":
            continue
        rank = entry["rank"]
        case = PRIVATE / "cases" / entry["key"]
        hidden = read(case / "hidden.json")
        raw = read(PRIVATE / "runs" / "api" / "trial" / f"{rank:03}.json")
        result = assess(entry, raw)
        if not result["complete"]:
            continue
        fields = {}
        wanted = hidden["baseline"].get("errors",[])
        for row in raw["results"]:
            name = row["name"]
            obs = row["trials"][0]["observations"]
            points = [d[:3] for d in obs["pair"]["diagnostics"]]
            fields[name] = dict(
                pair_count=len(points), distinct_points=len(set(map(tuple,points))),
                exact_location_multiset=sorted(wanted)==sorted(points),
                exact_unique_locations=set(map(tuple,wanted))==set(map(tuple,points)),
                pair_spans=obs["pair"]["spans"], variant_spans=obs["variant"]["spans"],
                pair_mismatch=result["mismatches"][name]["pair"],
                independent_mismatch=result["mismatches"][name]["variant"]
            )
        item = dict(rank=rank, key=entry["key"], original_status=result["status"],
                    expected_error_count=len(wanted), views=fields)
        if rank == 33:
            card = pool[rank-1]
            raw_program = git("cat-file","blob",card["pre_rev"]+":src/compiler/program.ts")
            program = raw_program.decode("utf-8-sig").replace("\r","")
            start = program.index("function getDiagnosticsHelper")
            block = program[start:program.index("function getSyntacticDiagnostics(",start)]
            assert "return getDiagnostics(sourceFile, cancellationToken);" in block
            assert "return sortAndDeduplicateDiagnostics(flatMap(program.getSourceFiles()" in block
            item["evidence"] = dict(path="src/compiler/program.ts", sha256=sha(raw_program),
                                    line=program.count("\n",0,start)+1,
                                    reported_duplicate_count=fields["reference"]["pair_count"]-fields["reference"]["distinct_points"])
        events.append(item)
    save(HERE/"edges.jsonl", b"".join(map(encode,events)))
    print("compared",len(events))
    print("full error-coordinate projection differs", [r["rank"] for r in events
          if not r["views"]["reference"]["exact_location_multiset"]])
    print("after unique coordinate projection", [r["rank"] for r in events
          if not r["views"]["reference"]["exact_unique_locations"]])
    print("wrong passes historical but misses independent", [r["rank"] for r in events
          if r["original_status"]=="stable_triplet" and not r["views"]["wrong"]["pair_mismatch"]])
    print("type-only mismatch on wrong version", [r["rank"] for r in events
          if r["original_status"]=="stable_triplet" and r["views"]["wrong"]["pair_mismatch"] == ["types"]])


if __name__ == "__main__":
    main()
