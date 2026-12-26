"""Воспроизводимая автономная проверка судьи на открытых, не финальных данных."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from ..worlds import generate
from . import decisions, migrations, provenance, release, retrieval
from .encoding import canonical, digest
from .journal import replay


def write_json(path, value):
    with path.open("xb") as stream:
        stream.write(canonical(value))


def check_fixtures(kit, out):
    checks = {}
    for name in ("i_iii", "iv_vi"):
        path = f"tools/check_{name}.py"
        saved = kit / "evidence" / f"open-{name.replace('_', '-')}.json"
        command = ["-I", "-S", "-B", "-X", "utf8", path]
        result = subprocess.run([sys.executable, *command], cwd=kit, capture_output=True)
        for label, content in [("stdout", result.stdout), ("stderr", result.stderr)]:
            (out / f"{name}.{label}").write_bytes(content)
        result.check_returncode()
        if canonical(json.loads(result.stdout)) != canonical(json.loads(saved.read_bytes())):
            raise ValueError(f"{path}: fixture differs")
        checks[name] = {"command": command, "exit": result.returncode, "sha256": digest(json.loads(result.stdout))}
    return checks


def check_journal(example, projects, out):
    replies = replay(example["commands"])
    if (digest(replies) != example["reply_sha256"] or len(replies) != example["expected_replies"]
            or list(map(digest, replies)) != example["step_sha256"]):
        raise ValueError("open Journal/1 mismatch")
    write_json(out / "open-replies.json", replies)
    counts = {}
    with projects.open(encoding="utf-8") as source, (out / "journal.jsonl").open("xb") as log:
        for record in map(json.loads, source):
            project = record["project"]
            inputs = digest(record["commands"])
            if inputs != record["input_sha256"] or project in counts:
                raise ValueError(f"invalid assignment {project}")
            results = replay(record["commands"])
            steps = list(map(digest, results))
            for idx, (actual, expected) in enumerate(zip(steps, record["step_sha256"], strict=True)):
                if actual != expected:
                    raise ValueError(f"{project} reply {idx}: {actual} != {expected}")
            if digest(results) != record["reference_sha256"]:
                raise ValueError(f"{project}: full replay mismatch")
            counts[project] = len(results)
            log.write(canonical({"project": project, "input_sha256": inputs, "steps": steps,
                                 "reply_sha256": digest(results)}) + b"\n")
    if len(counts) != 72 or sum(counts.values()) != 10368:
        raise ValueError("not the full historical input")
    return {"open_count": len(replies), "open_sha256": digest(replies),
            "old_projects": len(counts), "old_count": sum(counts.values())}


def check_open_worlds(out):
    """Только открытые dev/check. Эталон не запускает ни одну политику."""
    totals = {"trees": 0, "nodes": 0, "possible": 0, "fresh_checks": 0, "snapshots": 0, "measurements": 0}
    with (out / "worlds.jsonl").open("xb") as log:
        for split in ("dev", "check"):
            for index in (0, 1, 2):
                for series in ("I", "III", "VI"):
                    for case in generate(series, split, index):
                        visible, hidden = case["visible"], case["hidden"]
                        row = {"series": series, "project": case["project"], "case": case["case"],
                               "input_sha256": digest(case), "split": split, "index": index}
                        if series == "I":
                            tree = provenance.tree(visible, hidden)
                            totals["trees"] += 1
                            totals["nodes"] += tree["nodes"]
                            totals["possible"] += int(tree["possible"])
                            row["tree"] = tree
                        elif series == "III":
                            floor = 0
                            for step in visible["steps"]:
                                route = hidden["routes"][step["object"]]
                                if not step["allowed"]:
                                    continue
                                probe = {"object": step["object"], "link": step["link"],
                                         "channel": route, "fresh": True}
                                answer = {"probes": [probe], "decision": route}
                                result = migrations.judge(step, route, answer)
                                if not result["covered"] or result["cost"] != step["costs"][route]:
                                    raise ValueError(f"invalid mandatory cost {case['case']}")
                                totals["fresh_checks"] += 1
                                floor += result["cost"]
                            row["floor_sum"] = floor
                        else:
                            expected = decisions.outcomes(visible, hidden)
                            for key, value in expected.items():
                                receipt = decisions.measure(visible, hidden, key)
                                if decisions.judge(visible, hidden, receipt)["success"] != (value is not None):
                                    raise ValueError(f"invalid receipt {case['case']}")
                                totals["measurements"] += 1
                            row["instrument_sha256"] = digest(expected)
                        log.write(canonical(row) + b"\n")
        for case in generate("V", "dev", 0):
            visible = case["visible"]
            for size in (256, 4096, 65536):
                events = visible["events"][:size]
                proof = retrieval.certificate(events, visible["query"])
                fits = []
                for solution in proof["solutions"]:
                    records = [proof["records"][key] for key in solution]
                    fits.append(retrieval.judge(proof, {"status": "ok", "records": records})["success"])
                main = case["panel"] == "main"
                if bool(fits) != main or any(fits) != main:
                    raise ValueError(f"no fitting solution or guard not empty {case['case']}")
                totals["snapshots"] += 1
                log.write(canonical({"series": "V", "project": case["project"], "case": case["case"],
                                     "split": "dev", "index": 0, "length": size,
                                     "events_sha256": digest(events), "certificate_sha256": digest(proof),
                                     "solutions": len(fits), "fitting": sum(fits)}) + b"\n")
    return totals


def demo_seal(out):
    """Два диагностических ответа, не результаты соревнующихся политик."""
    ids = [{"series": "III", "project": "toy", "case": "new", "arm": a} for a in ("guess", "observed")]
    step = {"object": "two", "link": "local", "costs": [1, 2], "allowed": True}
    tasks = [{**key, "visible": step, "hidden": {"routes": {"two": 0}}} for key in ids]
    plan = release.register(out, tasks)
    probe = {"object": "two", "link": "local", "channel": 0, "fresh": True}
    answers = [{**key, "answer": {"decision": 0, "probes": [probe] if i else []}} for i, key in enumerate(ids)]
    seal = release.seal(out, plan, answers)
    released = release.release(out, tasks, plan, seal)
    results = json.loads((out / "verdicts.json").read_bytes())["rows"]
    if [r["verdict"]["success"] for r in results] != [False, True]:
        raise ValueError("unobserved action accepted or valid action rejected")
    return {"plan": plan, "seal": seal, "verdicts": released}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--projects", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out, kit = args.out, args.kit
    out.mkdir(parents=True, exist_ok=True)
    inputs = {"projects.jsonl": args.projects}
    for path in ("tools/check_i_iii.py", "tools/check_iv_vi.py",
                 "evidence/open-i-iii.json", "evidence/open-iv-vi.json"):
        inputs[path] = kit / path
    for name in ("oracle", "worlds"):
        directory = Path(__file__).parent.parent / name
        module_names = ("__init__", "provenance", "migrations", "decisions", "history")
        for path in directory.glob("*.py"):
            if name == "oracle" or path.stem in module_names:
                inputs[f"{name}/{path.name}"] = path
    write_json(out / "inputs.json", {name: hashlib.sha256(path.read_bytes()).hexdigest()
                                     for name, path in inputs.items()})
    example = json.loads(inputs["evidence/open-i-iii.json"].read_bytes())["II"]
    summary = {"fixtures": check_fixtures(kit, out),
               "journal": check_journal(example, args.projects, out),
               "open_worlds": check_open_worlds(out), "demo_release": demo_seal(out)}
    write_json(out / "summary.json", summary)
    print(canonical(summary).decode())


if __name__ == "__main__":
    main()
