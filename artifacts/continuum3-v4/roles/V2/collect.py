"""Сводка V2 без квитанций провайдера и личных путей. Печать только в каталог прогона."""
from pathlib import Path
import json
import sys

assert len(sys.argv) == 2
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import ROOT, W, ROLE, SRC, T, F, H, PIN, BLIND, sha, save, read, check, freeze, lock


def collect():
    stages = {}
    files = {}
    for kind in ("I", "II", "III", "IV", "V"):
        stage = read(ROOT / kind / "summary.json")
        assert stage["blind"] == BLIND and stage["pin"] == PIN
        log = check(ROOT / kind / "evidence.jsonl", stage["log_sha256"])
        assert all(isinstance(json.loads(line), dict) for line in log.splitlines())
        files[kind + "/evidence.jsonl"] = sha(log)
        stages[kind] = stage["result"]
    extras = read(ROOT / "extras2/checks.json")
    cases = read(ROOT / "reissue/cases.json")
    for path in ("extras2/checks.json", "reissue/cases.json"):
        files[path] = sha((ROOT / path).read_bytes())
    sources = {}
    for p in ROLE.glob("*.py"):
        raw = p.read_bytes()
        compile(raw, p.name, "exec")
        sources[p.name] = sha(raw)
    inputs = {
        "data/blind-handoff.json": BLIND, "assignments.json": lock["assignments_sha256"],
        "prereg.json": freeze["prereg_file"], "canonical_prereg": PIN, "core.json": freeze["core"],
        "delivery/MANIFEST.json": freeze["delivery"], "pilot/plan.json": lock["plan_file"],
        "journey/journey.json": freeze["journey"], "input-freeze.json": sha((T / "input-freeze.json").read_bytes()),
        "anchor.json": sha((H / "anchor.json").read_bytes()),
    }
    result = dict(stages=stages, checks=extras, reissue=cases, inputs=inputs, logs=files,
                  scripts=sources, runtime=dict(python=sys.version.split()[0], product="2.7.1",
                  core_modules=stage["modules"], research_files=stage["research_files"]))
    save(ROOT / "results.json", result)
    assert read(ROOT / "results.json") == result
    print("results.json", sha((ROOT / "results.json").read_bytes()))


if __name__ == "__main__":
    collect()
