"""III: отдельная оценка первых выборов после завершения назначений."""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from .branches import BRANCHES, present, read_selection
from .forms import CHOICE, MODELS, TEXTS, as_text
from .plans import SELECTION, assignments, digest, file_hash, ordered, read_lines, save, validate_blocks
from .receipts import index_receipts, observe, require


def verify_certificates(source, certificates):
    rows = list(read_lines(source))
    validate_blocks(rows)
    proofs = {}
    for certificate in read_lines(certificates):
        project = certificate["project"]
        require(project not in proofs and certificate["study"] == "III", "duplicate or wrong certificate")
        proofs[project] = certificate
    require(len(proofs) == len(rows), "wrong number of certificates")
    for row in rows:
        certificate = proofs.get(row["project"])
        require(certificate and certificate["case"] == row["case"]
                and certificate["row_sha256"] == digest(row), "wrong or stale certificate")
    return rows, proofs


def check_files(directory, source):
    manifest = json.loads((directory / "manifest.json").read_bytes())
    phase = manifest["phase"]
    require(phase in ("tune", "dev", "check", "final"), "wrong stage")
    require(manifest["source_sha256"] == file_hash(source), "wrong assignment source")
    require(manifest["builder"] == digest(manifest["scripts"]), "builder hash mismatch")
    for name, signature in manifest["scripts"].items():
        require(file_hash(Path(__file__).with_name(name)) == signature, f"builder drift: {name}")
    expected = ["plan.json", "rules.jsonl"]
    if phase != "tune":
        expected += ["selection.json", "visibility.jsonl", "assignments.jsonl"]
    for name in expected:
        require(file_hash(directory / name) == manifest[name.split(".")[0] + "_sha256"],
                f"file drift: {name}")
    return manifest


def expected_presentations(view, phase, styles, rule):
    # Пересобрать все тела из видимой истории, независимо от журналов. Никогда не отправлять.
    if phase == "tune":
        return {(role, style): as_text(view["history"], style) for role in MODELS for style in TEXTS}
    rev = len(view["history"]) + sum(not row["active"] for row in view["history"])
    snapshot = dict(history=view["history"], revision=rev, rule=rule)
    result = {}
    for role, style in styles.items():
        texts, _ = present(view, snapshot, snapshot, style)
        for branch in BRANCHES:
            if phase != "check" or branch != "TXT":
                result[role, branch] = texts[branch]
    return result


def judged_pairs(db, directory, source, rows, proofs):
    manifest = check_files(directory, source)
    phase = manifest["phase"]
    plan = json.loads((directory / "plan.json").read_bytes())
    if phase == "tune":
        queue = iter(plan.pop("assignments"))
        styles = None
    else:
        queue = read_lines(directory / "assignments.jsonl")
        styles = read_selection(directory / "selection.json", phase, source)["styles"]
    require(plan == dict(series=f"III-{phase}-v1", stage="check" if phase == "tune" else phase,
                         builder=manifest["builder"], contracts={"choice": CHOICE}), "wrong plan header")
    count = 0
    rules = read_lines(directory / "rules.jsonl")
    for (identity, view), rule in zip(ordered(rows), rules, strict=True):
        project = identity["project"]
        first = identity["world"] == "m0"
        proof = proofs[project]["mirrors"][0 if first else 1]
        result = None if proof["probe"] is None else dict(probe=proof["probe"], supports=proof["supports"])
        require(rule == dict(**identity, rule=result), "rules and certificates differ")
        if first:
            pair = defaultdict(list)
        forms = expected_presentations(view, phase, styles, rule["rule"])
        for expected in assignments(identity, view, forms):
            assigned = next(queue, None)
            require(assigned == expected, "incomplete, reordered or mismatched assignment")
            observation = observe(db, plan["series"], assigned, view, proof)
            pair[assigned["role"], assigned["branch"]].append(observation)
            count += 1
        if not first:
            yield project, pair
    require(next(queue, None) is None and count == manifest["assignments"], "extra or missing assignment")


def pair_result(mirrors):
    require([m["world"] for m in mirrors] == ["m0", "m1"], "invalid mirror pair")
    missing = "+".join(m["missing"] for m in mirrors if m["missing"])
    return dict(correct=all(m["correct"] for m in mirrors), valid=not missing, missing=missing or None,
                supported=all(m["supported"] for m in mirrors), sent=any(m["dispatched"] for m in mirrors),
                high=all(m["correct"] or not m["valid"] for m in mirrors))


def select_styles(pairs, proofs):
    statuses, successes, totals, usage, unknown = (Counter() for _ in range(5))
    models = defaultdict(set)
    for project, by_arm in pairs:
        variant = proofs[project]["variant"]
        for key, mirrors in by_arm.items():
            role, _ = key
            totals[key, variant] += 1
            successes[key, variant] += pair_result(mirrors)["correct"]
            for m in mirrors:
                statuses[key, m["state"]] += 1
                if m["transport"] == "received" and m["missing"] != "profile_mismatch":
                    models[role].add(m["model"])
                    statuses[key, "received"] += 1
                if m["total_tokens"] is None:
                    unknown[key] += 1
                else:
                    usage[key] += m["total_tokens"]
    styles, audit = {}, {}
    for role in MODELS:
        audit[role] = {}
        scores = {}
        priced = all(not unknown[role, style] for style in TEXTS)
        available = len(models[role]) == 1
        for style in TEXTS:
            key = role, style
            detail = {v: dict(correct=successes[key, v], n=totals[key, v])
                      for v in ("grid", "extra", "exact", "recover", "refuse")}
            score = sum(Fraction(successes[key, v], totals[key, v]) for v in ("grid", "extra")) / 2
            scores[style] = (-score, usage[key] if priced else 0, style)
            audit[role][style] = dict(by_variant=detail, accuracy_b=str(score),
                                      total_tokens=None if unknown[key] else usage[key],
                                      missing_usage=unknown[key], received=statuses[key, "received"],
                                      prepared=statuses[key, "prepared"], sending=statuses[key, "sending"])
            available &= bool(statuses[key, "received"]) and not (
                statuses[key, "prepared"] or statuses[key, "sending"])
        if available:
            styles[role] = min(scores, key=scores.get)
    return dict(criterion=SELECTION, styles=styles, complete=styles.keys() == MODELS.keys(),
                scores=audit, returned={role: sorted(values) for role, values in models.items()})


def selection_record(db, source, proofs, rows, directory, semantic_digest):
    require(json.loads((directory / "manifest.json").read_bytes())["phase"] == "tune", "expected tune")
    pairs = judged_pairs(db, directory, source, rows, proofs)
    return dict(**select_styles(pairs, proofs), stage="tune", source_sha256=file_hash(source),
                tune_manifest_sha256=file_hash(directory / "manifest.json"),
                tune_receipts_set_sha256=semantic_digest)


def merge_tune(pairs, tune_pairs, selected, proofs):
    observed_styles = []
    for (project, by_arm), (other, by_style) in zip(pairs, tune_pairs, strict=True):
        require(project == other, "different check pairs")
        observed_styles.append((other, by_style))
        for role, style in selected["styles"].items():
            by_arm[role, "TXT"] = by_style[role, style]
        yield project, by_arm
    recalculated = select_styles(observed_styles, proofs)
    require(all(selected[k] == v for k, v in recalculated.items()), "TXT choice drift")


def evaluate(args):
    rows, proofs = verify_certificates(args.source, args.certificates)
    inputs = [args.receipts]
    manifest = json.loads((args.plan_dir / "manifest.json").read_bytes())
    phase = manifest["phase"]
    if args.action == "score":
        require(phase != "tune", "use choose for TXT tuning")
        if phase == "check":
            require(args.tune_dir and args.tune_receipts, "missing original TXT series")
            inputs.append(args.tune_receipts)
        else:
            require(not args.tune_dir and not args.tune_receipts, "unexpected tuning series")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.out.parent) as work, closing(sqlite3.connect(Path(work) / "index")) as db:
        seals = index_receipts(db, inputs)
        if args.action == "choose":
            result = selection_record(db, args.source, proofs, rows, args.plan_dir, seals[args.receipts])
        else:
            from .tables import export
            pairs = judged_pairs(db, args.plan_dir, args.source, rows, proofs)
            if phase == "check":
                selected = read_selection(args.plan_dir / "selection.json", phase, args.source)
                require(selected["tune_manifest_sha256"] == file_hash(args.tune_dir / "manifest.json")
                        and selected["tune_receipts_set_sha256"] == seals[args.tune_receipts],
                        "wrong TXT series")
                tune = judged_pairs(db, args.tune_dir, args.source, rows, proofs)
                pairs = merge_tune(pairs, tune, selected, proofs)
            result = export(args.out, rows, pairs)
        require(not db.execute("SELECT 1 FROM attempts LIMIT 1").fetchone(), "unexpected receipt")
    if args.action == "choose":
        save(args.out, [result])
    else:
        result.update(phase=phase, source_sha256=file_hash(args.source),
                      builder=manifest["builder"], selection_sha256=manifest["selection_sha256"],
                      scoring={name: file_hash(Path(__file__).with_name(name))
                               for name in ("receipts.py", "scoring.py", "tables.py")},
                      plan_manifest_sha256=file_hash(args.plan_dir / "manifest.json"),
                      receipts_sha256=[file_hash(p) for p in inputs],
                      receipts_set_sha256=[seals[p] for p in inputs],
                      certificates_sha256=file_hash(args.certificates))
        save(args.out / "summary.json", [result])
    return result
