"""III: учёт назначений, равновесные композиции B, отдельная проверка A и диагностика C."""

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction

from .branches import BRANCHES
from .forms import MODELS, compact
from .plans import file_hash, save
from .scoring import pair_result

DESCRIPTIVE = (("RAW", "TXT"), ("FULL", "RAW"), ("FULL", "TXT_RULE"), ("ADAPTIVE", "FULL"),
               ("TXT_RULE", "TXT"), ("FULL", "SQL"), ("ONE", "RAW"), ("ADAPTIVE", "ONE"))
PRIMARY = ("ADAPTIVE", "TXT")
GUARD = ("ADAPTIVE", "ONE")
QUANTITIES = ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens",
              "visible_output_tokens", "elapsed_s", "usd", "min_usd", "max_usd")


def tally(counts, result):
    counts["n"] += 1
    for key in ("correct", "valid", "high", "sent", "supported"):
        counts[key] += result[key]
    if result["missing"]:
        counts["missing:" + result["missing"]] += 1


def measures(counts, mirrors):
    for m in mirrors:
        counts["mirrors"] += 1
        counts["received"] += m["transport"] == "received"
        for key in ("attempts", "dispatched", "completed", "format_valid", "valid", "correct",
                    "supported", "refusal", "required_refusal", "false_confidence"):
            counts["mirror_" + key] += m[key]
        for key in QUANTITIES:
            if m[key] is None:
                counts[key + "_unknown"] += 1
            else:
                counts[key] += Decimal(str(m[key]))


def summarize(counts):
    summary = {k: v for k, v in counts.items() if k not in QUANTITIES}
    for key in QUANTITIES:
        known = counts[key]
        summary[key + "_known_sum"] = str(known)
        summary[key] = None if counts[key + "_unknown"] else str(known)
    summary["usd_per_correct_pair"] = (str(counts["usd"] / counts["correct"])
                                       if summary["usd"] is not None and counts["correct"] else None)
    summary["completion"] = counts["valid"] / counts["n"]
    summary["accuracy_if_valid"] = counts["correct"] / counts["valid"] if counts["valid"] else None
    summary["accurate_per_assignment"] = counts["correct"] / counts["n"] if counts["sent"] else None
    return summary


def panel_row(blocks, role, block, contrast, metric):
    a, b = contrast
    variants = ("grid", "extra") if metric == "III" else ("exact",)
    result = dict(project=block, metric=metric, model=MODELS[role], candidate=a, baseline=b, sent=False)
    for key, branch in (("a", a), ("b", b)):
        groups = [blocks[role, block, variant, branch] for variant in variants]
        n = sum(g["n"] for g in groups)
        if not n or n != result.setdefault("n", n):
            raise ValueError("unbalanced comparison")
        for name, field in (("", "correct"), ("_hi", "high"), ("_completion", "valid")):
            fractions = (Fraction(g[field], g["n"]) for g in groups)
            result[key + name] = float(sum(fractions) / len(groups))
        result[key + "_lo"] = result[key]
        result[key + "_done"] = sum(g["valid"] for g in groups)
        result[key + "_sum"] = sum(g["correct"] for g in groups)
        missing = Counter()
        for g in groups:
            missing.update({k[8:]: v for k, v in g.items() if k.startswith("missing:")})
        result[key + "_missing"] = dict(missing)
        result["sent"] |= any(g["sent"] for g in groups)
    return result


def state(result):
    return "missing" if not result["valid"] else "correct" if result["correct"] else "wrong"


def comparisons(counts, outcomes, observations):
    for left, right in (PRIMARY, *DESCRIPTIVE):
        x, y = outcomes[left], outcomes[right]
        row = counts[left, right]
        row[state(x) + "/" + state(y)] += 1
        row["n"] += 1
        row["equal_bodies"] += all(a["body_sha256"] == b["body_sha256"]
                                   for a, b in zip(observations[left], observations[right], strict=True))
        row["both_valid"] += x["valid"] and y["valid"]
        row["difference"] += int(x["correct"]) - int(y["correct"])
        row["difference_both_valid"] += (int(x["correct"]) - int(y["correct"])) * (x["valid"] and y["valid"])
        row["baseline_errors_or_missing"] += not y["correct"]


def role_tables(out, role, roster, grouped):
    rows = []
    for block in roster:
        rows.append(panel_row(grouped, role, block, PRIMARY, "III"))
        rows.append(panel_row(grouped, role, block, GUARD, "III_guard"))
    save(out / (role + ".jsonl"), rows)
    for contrast in DESCRIPTIVE:
        path = out / (role + "-" + "-".join(contrast) + ".jsonl")
        save(path, (panel_row(grouped, role, b, contrast, "III") for b in roster))
    main = [r for r in rows if r["metric"] == "III"]
    if not any(r["sent"] for r in main):
        return dict(status="not_dispatched")
    return dict(status="observed", clusters=len(main),
                difference=sum(r["a"] - r["b"] for r in main) / len(main),
                txt_ceiling=sum(1 - r["b"] for r in main) / len(main))


def export(out, rows, pairs):
    roster = [dict(project=r["project"], case=r["case"], private=r["private"],
                   domain=r["visible"]["mirrors"][0]["domain"]) for r in rows]
    return aggregate(out, roster, pairs)


def aggregate(out, rows, pairs):
    out.mkdir(parents=True, exist_ok=False)
    projects = {row["project"]: row for row in rows}
    blocks = sorted({row["private"]["block"] for row in rows})
    save(out / "roster.jsonl", rows)
    save(out / "blocks.json", [blocks])
    grouped, summary, joint = defaultdict(Counter), defaultdict(Counter), defaultdict(lambda: defaultdict(Counter))
    models, cells, cross = defaultdict(set), defaultdict(Counter), Counter()
    observations = 0
    with (out / "observations.jsonl").open("xb") as trace:
        for project, by_arm in pairs:
            row = projects.pop(project)
            meta, domain = row["private"], row["domain"]
            block, variant = meta["block"], meta["variant"]
            for role in MODELS:
                results, by_name = {}, {}
                for branch in BRANCHES:
                    mirrors = by_arm[role, branch]
                    by_name[branch] = mirrors
                    result = pair_result(mirrors)
                    results[branch] = result
                    versions = {m["model"] for m in mirrors if m["transport"] == "received"
                                and m["missing"] != "profile_mismatch"}
                    models[role].update(versions)
                    version = ",".join(sorted(versions)) or "unavailable"
                    tally(grouped[role, block, variant, branch], result)
                    for label in (version, "all"):
                        counts = summary[role, label, branch, variant]
                        tally(counts, result)
                        measures(counts, mirrors)
                    coordinates = (role, branch, variant, domain, meta["component"], meta["position"], meta["order"])
                    tally(cells[coordinates], result)
                    for m in mirrors:
                        cross[(*coordinates, m["world"], m["required_index"], m["answer_index"],
                               m["missing"], m["model"])] += 1
                        item = dict(**m, case=row["case"], analysis_branch=branch, domain=domain, **meta)
                        trace.write((compact(item) + "\n").encode())
                        observations += 1
                comparisons(joint[role, variant], results, by_name)
    if projects:
        raise ValueError("omitted projects")
    info = {}
    for role in MODELS:
        returned = sorted(models[role])
        report = (dict(status="mixed_returned_models_no_panel") if len(returned) > 1
                  else role_tables(out, role, blocks, grouped))
        info[role] = dict(returned=returned, **report)
    save(out / "branches.jsonl", (dict(role=r, returned=v, branch=b, variant=k, **summarize(counts))
                                  for (r, v, b, k), counts in sorted(summary.items())
                                  if (v == "all") == (len(models[r]) <= 1)))
    save(out / "joint.jsonl", (dict(role=r, variant=v, candidate=a, baseline=b, **counts)
                               for (r, v), matrix in sorted(joint.items()) if len(models[r]) <= 1
                               for (a, b), counts in sorted(matrix.items())))
    fields = ("role", "branch", "variant", "domain", "component", "position", "order")
    save(out / "cells.jsonl", (dict(zip(fields, coords, strict=True), **counts) for coords, counts in cells.items()
                               if len(models[coords[0]]) <= 1))
    fields += ("world", "required_index", "answer_index", "missing", "returned")
    save(out / "cross.jsonl", (dict(zip(fields, coords, strict=True), n=n) for coords, n in cross.items()))
    return dict(observations=observations, roles=info, blocks=len(blocks),
                files={path.name: file_hash(path) for path in out.glob("*.json*")})
