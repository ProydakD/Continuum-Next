"""CLI роли I: полный открытый пилот либо отдельный запуск координатора после допуска."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess
import sys
from time import perf_counter_ns

from .. import memory, worlds
from . import controls
from .aggregate import summarize
from .policy import ARMS, BASES
from .profile import profile
from .runner import assign, execute, score
from .transfer import raw


def save(name, value):
    with name.open("xb") as stream:
        stream.write(raw(value)+b"\n")


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def sources():
    base = Path(__file__).resolve().parents[1]
    files = [p for d in ("provenance", "memory", "sql") for p in (base/d).glob("*.py")]
    files += [base/p for p in ("worlds/__init__.py", "worlds/provenance.py",
                               "oracle/provenance.py", "oracle/encoding.py")]
    return {p.relative_to(base).as_posix(): sha(p) for p in files}


def open_check(out, kit, wheel):
    test = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8", "tools/check_i_iii.py"],
                          cwd=kit, capture_output=True, check=True)
    expected = json.loads((kit/"evidence/open-i-iii.json").read_bytes())["I"]
    if json.loads(test.stdout)["I"] != expected:
        raise RuntimeError("kit result I differs")
    v5 = controls.V5
    paths = [v5/"roles/counterexamples/results/cover.json", v5/"runs/II/events-002.jsonl.xz",
             Path("experiments/continuum3_v5/false_evidence/policy.py")]
    inputs = {str(p.as_posix()): sha(p) for p in paths}
    inputs.update({p: sha(kit/p) for p in ("research/I-PROVENANCE.md", "research/TRANSFER6.md",
                                           "tools/check_i_iii.py", "evidence/open-i-iii.json")})
    save(out/"controls.json", dict(inputs=inputs, kit=expected, exit=test.returncode,
                                   **controls.run(out, wheel)))


def run(args):
    out, wheel = args.out, args.wheel
    final = args.final_seed is not None
    if final != (args.freeze is not None) or args.count < 1:
        raise ValueError("use --final-seed and --freeze together; --count must be positive")
    package = memory.provenance(wheel)
    if wheel is not None and package["version"] != "2.7.3":
        raise RuntimeError("--wheel is reserved for accepted 2.7.3")
    rules = dict(protocol="continuum.transfer/6", sources=sources(), wheel_sha=package["sha256"],
                 arms=list(ARMS), eligible=list(BASES), weights="1/8; 1/2 inside cell; equal projects",
                 tie_break=["main desc", "guard desc", "total_cost asc", "arm asc"])
    if final:
        frozen = json.loads(args.freeze.read_bytes())
        if wheel is None or frozen["rules"] != rules or frozen["base"] not in BASES:
            raise RuntimeError("not frozen for this code or wheel")
        seed = args.final_seed.read_bytes()
        splits = ("final",)
        prefix = dict(freeze_sha=sha(args.freeze), seed_sha=sha(args.final_seed))
    else:
        splits, prefix = ("dev", "check"), {}
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(out)
    save(out/"start.json", dict(start=utc(), python=platform.python_version(), package=package,
                                origin=memory.load_store(wheel).__file__, count=args.count,
                                splits=splits, rules=rules, **prefix))
    if not final:
        open_check(out, args.kit, wheel)
    for split in splits:
        folder = out/split
        folder.mkdir()
        t = perf_counter_ns()
        if final:
            families = list(worlds.closed_families("I", args.count, nonce=seed))
        else:
            families = [worlds.generate("I", split, i) for i in range(args.count)]
        assign(folder, split, families)
        save(folder/"assigned.json", dict(at=utc(), assignments=sha(folder/"assignments.jsonl"),
                                          public=sha(folder/"public.jsonl")))
        execute(folder, families, wheel)
        saved = sha(folder/"submissions.jsonl")
        score(folder, families)
        summary = summarize(folder, frozen["base"] if final else None)
        save(folder/"summary.json", summary)
        save(folder/"complete.json", dict(at=utc(), submissions_sha=saved, scores_sha=sha(folder/"scores.jsonl"),
                                          wall_ns=perf_counter_ns()-t))
        save(folder/"profile.json", profile(folder, summary["base"]))
        print(raw(dict(split=split, projects=summary["projects"], base=summary["base"],
                       delta={k: v["delta"] for k, v in summary["comparisons"].items()})).decode(), flush=True)
    for name in ("rows.jsonl", "roster.json"):
        (out/name).write_bytes((folder/name).read_bytes())
    if not final:
        save(out/"freeze.json", dict(rules=rules, base=summary["base"],
                                     check_scores_sha=sha(folder/"scores.jsonl"), at=utc()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--count", type=int, default=4)
    parser.add_argument("--final-seed", type=Path)
    parser.add_argument("--freeze", type=Path)
    run(parser.parse_args())
