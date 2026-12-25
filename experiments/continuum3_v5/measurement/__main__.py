"""III: запечатать приборы до отправки или произвести только локальные проверки после фиксации ответов."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path

from .lab import device, digest, evaluate, require, tally, wire


def rows(path):
    with path.open("rb") as stream:
        for line in stream:
            yield json.loads(line)


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prepare(source, certificates, folder, seed):
    folder.mkdir(parents=True, exist_ok=False)
    seen = set()
    with (folder / "devices.jsonl").open("xb") as output:
        for task, cert in zip(rows(source), rows(certificates), strict=True):
            require(digest(task) == cert["row_sha256"] and task["project"] == cert["project"]
                    and task["case"] == cert["case"] and cert["study"] == "III", "foreign certificate")
            for world, view, proof in zip(("m0", "m1"), task["visible"]["mirrors"], cert["mirrors"], strict=True):
                key = (task["project"], task["case"], world)
                require(key not in seen, "duplicate mirror")
                seen.add(key)
                rig = device(seed, *key, view)
                require(proof["probe"] == rig["target"] and (proof["probe"] is None
                        or proof["supports"] == rig["requires"]), "meter address disagreement")
                output.write(wire(rig) + b"\n")
    require(seen, "empty panel")
    meta = dict(devices=len(seen), seed_sha256=digest(seed), source=sha(source), oracle=sha(certificates),
                lab=sha(Path(__file__).with_name("lab.py")), devices_sha256=sha(folder / "devices.jsonl"))
    (folder / "devices.json").write_bytes(wire(meta) + b"\n")
    return meta


def key(row):
    return row["project"], row["case"], row["world"], row["role"]


def score(folder, visibility, observations, output):
    seal = json.loads((folder / "devices.json").read_bytes())
    require(seal["devices_sha256"] == sha(folder / "devices.jsonl")
            and seal["lab"] == sha(Path(__file__).with_name("lab.py")), "meter drift")
    devices = {(r["project"], r["case"], r["mirror"]): r for r in rows(folder / "devices.jsonl")}
    require(len(devices) == seal["devices"], "duplicate or missing devices")
    visible = {}
    for r in rows(visibility):
        k = key(r)
        require(k not in visible and k[:3] in devices and k[-1] in {"primary", "replication"}
                and set(r["visible_ids"]) == {"ONE", "FULL", "RAW", "EMPTY", "TXT_RULE", "TXT", "ADAPTIVE",
                                              "NOISE", "SQL"}, "invalid presentation")
        visible[k] = r["visible_ids"]
    require(len(visible) == 2 * len(devices), "missing presentation")
    assignments, dispatches, totals = set(), set(), {}
    evidence = dict(visibility=sha(visibility), observations=sha(observations), devices=seal["devices_sha256"])
    output.mkdir(parents=True, exist_ok=False)
    (output / "fixed.json").write_bytes(wire(evidence) + b"\n")
    with (output / "actions.jsonl").open("xb") as stream:
        for r in rows(observations):
            k, arm = key(r), r["analysis_branch"]
            require(k in visible and arm in visible[k], "duplicate or unassigned arm")
            require(r["assignment_id"] not in assignments and r["dispatch_id"] not in dispatches,
                    "reused decision")
            assignments.add(r["assignment_id"])
            dispatches.add(r["dispatch_id"])
            action = evaluate(devices[k[:3]], r, visible[k].pop(arm))
            stream.write(wire(action) + b"\n")
            tally(totals, action)
    require(not any(visible.values()), "incomplete comparisons")
    require(evidence["observations"] == sha(observations), "observation drift")
    summary = dict(entries=len(assignments), **evidence, totals=totals, actions=sha(output / "actions.jsonl"))
    (output / "summary.json").write_bytes(wire(summary) + b"\n")
    return {k: v for k, v in summary.items() if k != "totals"}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cmds = cli.add_subparsers(dest="action", required=True)
    build = cmds.add_parser("prepare")
    build.add_argument("source", type=Path)
    build.add_argument("certificates", type=Path)
    build.add_argument("folder", type=Path)
    build.add_argument("--seed", type=int, required=True)
    act = cmds.add_parser("score")
    act.add_argument("folder", type=Path)
    act.add_argument("visibility", type=Path)
    act.add_argument("observations", type=Path)
    act.add_argument("out", type=Path)
    args = cli.parse_args()
    result = (prepare(args.source, args.certificates, args.folder, args.seed) if args.action == "prepare"
              else score(args.folder, args.visibility, args.observations, args.out))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
