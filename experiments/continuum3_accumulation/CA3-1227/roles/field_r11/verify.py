"""Read back closed technical evidence without starting Docker or writing to the source pool."""
import argparse
import base64
from collections import Counter
from datetime import datetime
import gzip
from assemble import packet
from bench import FLAGS, IMAGE, VERIFY_ON, entries, verify_lock
from common import HERE, PRIVATE, encode, lines, read, save, series, sha
from judge import assess, smoke_ok

LOCK = HERE / "lock.json"


def manifest(base):
    paths = sorted(p for p in base.rglob("*") if p.is_file() and p != HERE/"SHA256SUMS")
    assert not any(p.is_symlink() for p in paths)
    return "".join(sha(p.read_bytes()) + "  " + p.relative_to(base).as_posix() + "\n" for p in paths).encode()


def readback(archive, bucket, entry, full=False):
    campaign = archive.name
    setup = bucket == "setup"
    name = f"{entry['rank']:03}.json"
    receipt = read(archive / bucket / name)
    closed = PRIVATE / "runs" / campaign / bucket / name
    raw = read(closed)
    assert receipt["raw"] == sha(closed.read_bytes())
    summary = dict(rank=entry["rank"], smoke=smoke_ok(raw)) if setup else assess(entry, raw)
    assert receipt["summary"] == summary
    start, end = [datetime.fromisoformat(receipt[k]) for k in ("started", "ended")]
    assert start < end and start > datetime.fromisoformat(read(LOCK)["utc"])
    driver = (HERE / ("diagnose.cjs" if campaign == "first" else f"diagnose-{campaign}.cjs")).read_bytes()
    assert receipt["driver"] == sha(driver)
    env = read(archive / "environment.json")
    assert env == dict(image=IMAGE, id=receipt["image"], flags=FLAGS, lock=sha(LOCK.read_bytes()))
    assert receipt["original"] == entry["judge"]
    assert receipt["effective"] == sha(encode([entry["judge"], sha(driver), env["id"], FLAGS]))
    cmd = ["docker", "run", *FLAGS, env["id"], "--max-old-space-size=960", "-"]
    assert receipt["command"] == sha(encode(cmd))
    if full:
        material = packet(entry, smoke=setup)
        compressed = gzip.compress(encode(material), compresslevel=2, mtime=0)
        script = driver + b'\nrun("' + base64.b64encode(compressed) + b'").catch(()=>{process.exitCode=2});\n'
        assert receipt["script"] == sha(script)
    return receipt, raw, start, end


def summarize(archive, full=False):
    queue = entries()
    by_rank = {entry["rank"]:entry for entry in queue}
    setup = []
    timeline = []
    if archive.name == "api":
        adapter_lock = read(HERE / "lock-api.json")
        assert all(sha((HERE / p).read_bytes()) == h for p,h in adapter_lock["source"].items())
    for rank in VERIFY_ON:
        name = f"{rank:03}.json"
        if not (archive/"setup"/name).exists():
            continue
        receipt, raw, start, end = readback(archive, "setup", by_rank[rank], full)
        timeline.append((start,end))
        setup.append(receipt["summary"])
    evaluations = []
    observed_trials = 0
    judges = Counter()
    for entry in queue:
        rank = entry["rank"]
        case = PRIVATE / "cases" / entry["key"]
        assert sha((case/"meta.json").read_bytes()) == entry["meta"]
        meta = read(case / "meta.json")
        assert sha((case/"task.txt").read_bytes()) == entry["task"]
        assert sha((case/"hidden.json").read_bytes()+encode(meta["environment"])) == entry["judge"]
        path = archive/"trial"/f"{rank:03}.json"
        if not path.exists():
            break
        assert len(setup) == len(VERIFY_ON) and all(t["smoke"] for t in setup)
        receipt, raw, start, end = readback(archive, "trial", entry, full)
        timeline.append((start,end))
        summary = receipt["summary"]
        observed_trials += sum(len(v.get("trials",[])) for v in raw.get("results",[]))
        row = dict(key=entry["key"], rank=rank, status=summary["status"], ms=summary["ms"],
                   signal=entry["signal"], caveat=entry["caveat"],
                   receipt=sha(path.read_bytes()))
        if summary["complete"]:
            row.update(reasons=summary["reasons"])
            for name in ("parent_passes_codes","wrong_passes_codes","parent_passes_pair","wrong_passes_pair"):
                row[name]=summary[name]
            matches = summary["mismatches"]
            if not any(matches["reference"].values()) and not any(m["control"] for m in matches.values()):
                judges["working_controls_reference"] += 1
                for view in ("codes","pair"):
                    for variant in ("parent","wrong"):
                        if row[f"{variant}_passes_{view}"] and matches[variant]["variant"]:
                            judges[f"{view}_misses_{variant}_independent_failure"] += 1
                if not matches["parent"]["pair"] and matches["parent"]["variant"]:
                    judges["historical_screen_would_not_see_parent"] += 1
        evaluations.append(row)
    assert len(evaluations) == len(list((archive/"trial").glob("*.json")))
    assert all(prev[1] <= curr[0] for prev,curr in zip(timeline,timeline[1:]))
    if archive.name == "api":
        assert timeline[0][0] > datetime.fromisoformat(adapter_lock["utc"])
    result = dict(campaign=archive.name, lock=sha(LOCK.read_bytes()), setup=setup, prefix_attempts=len(evaluations),
                  planned=len(queue), statuses=Counter(t["status"] for t in evaluations),
                  stable_ranks=[r["rank"] for r in evaluations if r["status"]=="stable_triplet"],
                  stable_signals=Counter(r["signal"] for r in evaluations if r["status"]=="stable_triplet"),
                  overlapping_reasons=Counter(reason for t in evaluations for reason in t.get("reasons",[])),
                  trials_returned=observed_trials, simplified_judge=judges,
                  elapsed_container_ms=sum(int((end-start).total_seconds()*1000) for start,end in timeline),
                  runner_ms=sum(t["ms"] or 0 for t in evaluations))
    print(result)
    return evaluations, result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--seal", action="store_true")
    args = parser.parse_args()
    verify_lock()
    if args.collect or args.seal:
        assert not (HERE/"SHA256SUMS").exists()
    for archive in sorted((HERE/"receipts").glob("*")):
        if not archive.is_dir():
            continue
        rows, result = summarize(archive, full=args.full)
        if args.collect:
            series(HERE / ("results-"+archive.name+".jsonl"), rows)
            save(HERE / ("totals-"+archive.name+".json"), encode(result))
        elif (HERE / ("totals-"+archive.name+".json")).exists():
            assert lines("results-"+archive.name, HERE) == rows
            assert read(HERE / ("totals-"+archive.name+".json")) == result
    if (HERE / "portable.json").exists():
        from portable import check
        info = read(HERE / "portable.json")
        check((PRIVATE / "portable" / (info["key"] + ".tar.gz")).read_bytes(), info["sha256"])
    if args.seal:
        save(HERE / "private.sha256", manifest(PRIVATE))
        save(HERE / "SHA256SUMS", manifest(HERE))
    if (HERE / "SHA256SUMS").exists():
        assert (HERE/"private.sha256").read_bytes() == manifest(PRIVATE)
        assert (HERE/"SHA256SUMS").read_bytes() == manifest(HERE)
        print("verified",sha((HERE/"SHA256SUMS").read_bytes()))


if __name__ == "__main__":
    main()
