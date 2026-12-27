"""Two local, write-once checkpoints: code before stimuli; registration before outcomes."""
import argparse
import stat
from zipfile import ZipFile, ZIP_DEFLATED

from .files import ROOT, CONFIG, SEED, dump, jsonl, read, ref, rows, sha, utc, write
from .oracle.release import INPUTS, KEYS, RAW as REFERENCE_OUTPUT, checksums
from .readers import REG, RAW, jobs, session_plan, script
from .replay import FIXED
from .state import BASE

ANCHORS = REG / "anchors"
DESIGN = REG / "protocol.json"
FINAL = ("transfer", "context", "known", "metered")


def manifest(paths):
    return "".join(f"{sha(path)}  {ref(path)}\n" for path in sorted(set(paths), key=ref))


def paths_under(*paths):
    result = []
    for path in paths:
        if path.is_file():
            result.append(path)
        elif path.is_dir():
            result.extend(p for p in path.rglob("*") if p.is_file())
        else:
            raise FileNotFoundError(path)
    for path in result:
        if ("__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}
                or path.name.startswith(".env") or path.is_symlink()):
            raise ValueError(f"Unexpected file {path.name}")
    return result


def group(paths):
    if not paths:
        raise ValueError("Empty group")
    return sha(manifest(paths))


def validate(checkpoint):
    content = {}
    for entry in checkpoint.read_text(encoding="utf-8").splitlines():
        checksum, name = entry.split("  ", 1)
        path = ROOT / name
        if name != ref(path) or name in content or path.is_symlink() or checksum != sha(path):
            raise ValueError(f"Checkpoint mismatch: {name}")
        content[name] = checksum
    if not content:
        raise ValueError("Empty checkpoint")
    return content


def before(measurements=False):
    if any((ROOT / file).exists() for file in KEYS | REFERENCE_OUTPUT):
        raise ValueError("Key already opened")
    if not measurements and any((ROOT / file).exists() for file in INPUTS):
        raise ValueError("Stimuli already opened")
    for p in (ROOT/"raw/heldout_c", ROOT/"raw/heldout_b"):
        if p.exists():
            raise ValueError("Outcomes already present")
    for stage in FINAL:
        if session_plan(stage).exists():
            for job in jobs(stage):
                if (RAW / job["session_id"] / "1.json").exists():
                    raise ValueError("A reader already answered")


def code():
    before()
    anchor = ANCHORS / "before-stimuli.sha256"
    files = paths_under(ROOT/"src", ROOT/"tests", ROOT/"corpus", REG, ROOT/"audit/reference",
                        ROOT/"requirements-live.txt", ROOT/"raw/environment", ROOT/"raw/baseline")
    dump(ANCHORS / "code.json", dict(utc=utc(), stage="before_stimuli", git=BASE,
         source=group(paths_under(ROOT/"src")), oracle_manifest=sha(REG/"oracle_heldout.sha256")))
    files.append(ANCHORS / "code.json")
    write(anchor, manifest(files))
    print("CODE", len(validate(anchor)), sha(anchor))


def configure():
    before(True)
    validate(ANCHORS/"before-stimuli.sha256")
    for name in INPUTS:
        if sha(ROOT / name) != checksums(ROOT)[name]:
            raise ValueError("Changed inputs")
    baseline = read(REG/"package/protocol/registration.template.json")
    blocks = {stage: jobs(stage) for stage in FINAL}
    expected = dict(transfer=72, context=6, known=6, metered=63)
    if {stage: len(v) for stage, v in blocks.items()} != expected:
        raise ValueError("Unexpected reader plan")
    names = {j["session_id"] for stage in FINAL for j in blocks[stage]}
    if len(names) != sum(expected.values()) or any((RAW/s/"1.json").exists() for s in names):
        raise ValueError("Reused reader")
    candidates = read(ROOT / "corpus/selection.json")
    if not all(c["accepted"] and c["accepted_count"] == 8 for c in candidates):
        raise ValueError("Corpus changed")
    for name in ("B-heldout.jsonl", "C-heldout-machines.jsonl"):
        if len(rows(REG / name)) != (1584 if name.startswith("B") else 2310):
            raise ValueError(f"Schedule: {name}")
    invites = [dict(session_id=j["session_id"], wave=stage, turn=turn,
                    prompt=script(j["session_id"], turn), config=CONFIG)
               for stage in FINAL for j in blocks[stage] if not j["api"] for turn in (1, 2)]
    jsonl(REG/"invitations.jsonl", invites)
    assignment_files = sorted(p for p in REG.glob("*.jsonl") if "heldout" in p.name
                              or any(p.name.startswith(s+"-") for s in FINAL))
    prompt_files = [RAW / name / "1.txt" for name in names] + [REG/"invitations.jsonl"]
    digests = dict(protocol=group(paths_under(REG/"package/protocol", *REG.glob("*.md"))),
                   assignments=group(assignment_files), scoring=group(paths_under(ROOT/"src")),
                   oracle=sha(REG/"oracle_heldout.sha256"), corpus=group(paths_under(ROOT/"corpus")),
                   prompts=group(prompt_files), environment=group(paths_under(ROOT/"raw/environment")))
    split = baseline["split"]
    split["dev"] = [c["family"] for c in candidates if c["split"] == "dev"]
    split["held_out"] = [c["family"] for c in candidates if c["split"] == "heldout"]
    split["overlap_audit"] = "corpus/overlap.json"
    baseline["randomization"].update(seed=SEED, counterbalance="registration/design.md",
         assignments_file=[ref(p) for p in assignment_files], native_sensitivity_repeats=1,
         A_seed=27420261227, B_seed=27423100, C_seed=27420261227)
    projects = baseline["primary"]
    for track in FIXED:
        projects[track]["control"] = FIXED[track]
    projects["A"].update(candidate="contrast_targeted", budget_per_block="2 checks / 8 events",
                         token_meter="bytes and local o200k_base file estimates only", sessions=72,
                         safe_dev_diagnostic="diverse_targeted", critical="any false final use")
    projects["B"].update(candidate="joint", timing_protocol="registration/B-method.md",
                         cost_horizon=1, repeats_per_temperature=3, thermal_weights=[0.5, 0.5])
    projects["C"].update(candidate="combined", input_token_budget=5120, block_size=8, scenario="late",
                         token_meter="sum Responses usage.input_tokens; replay entire visible first turn",
                         metered_sessions=63, output_caps=[768,4096], model=CONFIG, service_tier="default",
                         protocol="registration/C-method.md", api_ceiling_usd=10)
    baseline.update(status="registered", run_id="field-20261227", evaluated_sha=BASE,
                    protocol_version="CN274-T8/field-1", freeze_utc=utc(), artifacts_sha256=digests,
                    stopping_rule="All planned first attempts; no efficacy stop. USD cap takes precedence.",
                    missing_data_rule="registration/design.md#отказы", reviewer="/root/methods",
                    deviations=["registration/design.md", "registration/pilot/development.md"],
                    isolation="organizational for native readers; public packets, no tools for API",
                    source_snapshot=sha(ANCHORS/"before-stimuli.sha256"),
                    preflight_controls={"A": "derived/calibration/summary.json",
                                        "B": "derived/dev_b/summary.json", "C": "derived/dev_c/choice.json"})
    dump(DESIGN, baseline)
    write(ANCHORS/"protocol.sha256", manifest([DESIGN]))
    all_inputs = paths_under(REG, ROOT/"src", ROOT/"tests", ROOT/"corpus", ROOT/"raw",
                             ROOT/"audit/reference", ROOT/"requirements-live.txt", ROOT/"derived",
                             ROOT/"counterexamples")
    checkpoint = ANCHORS / "before-run.sha256"
    write(checkpoint, manifest(all_inputs))
    frozen = validate(checkpoint)
    archive = ANCHORS / "before-run.zip"
    with ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=6) as z:
        for name in sorted([*frozen, ref(checkpoint)]):
            z.write(ROOT/name, name)
    write(ANCHORS / "archive.sha256", manifest([archive]))
    archive.chmod(stat.S_IREAD)
    print("REGISTERED", baseline["freeze_utc"], len(frozen), sha(DESIGN), sha(archive))


def check():
    validate(ANCHORS/"before-stimuli.sha256")
    validate(ANCHORS/"protocol.sha256")
    validate(ANCHORS/"archive.sha256")
    names = validate(ANCHORS/"before-run.sha256")
    names[ref(ANCHORS/"before-run.sha256")] = sha(ANCHORS/"before-run.sha256")
    with ZipFile(ANCHORS/"before-run.zip") as z:
        if sorted(z.namelist()) != sorted(names):
            raise ValueError("Membership of sealed snapshot changed")
        for name, digest in names.items():
            if sha(z.read(name)) != digest:
                raise ValueError(name)
    return dict(registered=read(DESIGN)["freeze_utc"], sealed_files=len(names), sha256=sha(DESIGN))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("op", choices=["code", "register", "check"])
    op = cli.parse_args().op
    if op == "code":
        code()
    elif op == "register":
        configure()
    else:
        print(check())
