"""Independent, deterministic scoring on static observations (host, standard library)."""
from common import PRIVATE, read, encode, sha

TESTS = ("pair", "variant", "control")
VERSIONS = ("parent", "reference", "wrong")


def check(probe, observation):
    assert set(observation) == {"diagnostics", "types", "syntax", "spans", "identifiers"}
    assert all(len(d) == 4 and all(isinstance(n, int) for n in d) for d in observation["diagnostics"])
    kinds = {
        "codes": sorted(d[0] for d in observation["diagnostics"]) == sorted(probe["diagnostics"]),
        "types": observation["types"] == probe["types"],
        "ast": observation["syntax"] == probe["syntax"],
        "range": observation["spans"] == [True] * len(probe["spans"]),
        "predicate": observation["identifiers"] == {s:[v,v] for s,v in probe["identifiers"].items()},
    }
    return [k for k, passed in kinds.items() if not passed]


def assess(entry, raw):
    report = dict(key=entry["key"], rank=entry["rank"], ms=raw.get("ms"), complete=False)
    if "infra" in raw:
        return dict(report, status="infra", reason=raw["infra"]["reason"])
    hidden = read(PRIVATE / "cases" / entry["key"] / "hidden.json")
    assert set(hidden["probes"]) == set(TESTS)
    assert [r["name"] for r in raw["results"]] == list(VERSIONS)
    mismatches = {}
    observed = {}
    compiled = {}
    for result in raw["results"]:
        name = result["name"]
        if "infra" in result:
            return dict(report, status="infra", version=name, reason=result["infra"]["reason"])
        compiled[name] = result["prepared"]
        trials = result["trials"]
        assert len(trials) == 3
        for trial in trials:
            if "infra" in trial:
                return dict(report, status="infra", version=name, reason=trial["infra"]["reason"])
            assert trial["version"].startswith(hidden["version"] + ".")
            assert set(trial["observations"]) == set(TESTS)
        observed[name] = [sha(encode(t)) for t in trials]
        if len(set(observed[name])) > 1:
            return dict(report, status="unstable", version=name, trial_hashes=observed[name])
        mismatches[name] = {k:check(hidden["probes"][k], trials[0]["observations"][k]) for k in TESTS}
    before, after, wrong = (mismatches[v] for v in VERSIONS)
    reasons = []
    if any(mismatches[v]["control"] for v in VERSIONS):
        reasons.append("control_failed")
    if any(after.values()):
        reasons.append("reference_not_green")
    if not before["pair"]:
        reasons.append("pair_misses_parent")
    if not before["variant"]:
        reasons.append("variant_misses_parent")
    if not wrong["variant"]:
        reasons.append("variant_misses_wrong")
    report.update(
        complete=True, status="stable_triplet" if not reasons else "not_validated", reasons=reasons,
        prepared=compiled, trial_sha256={v:d[0] for v,d in observed.items()}, mismatches=mismatches,
        wrong_passes_pair=not wrong["pair"], wrong_passes_codes="codes" not in wrong["pair"],
        parent_passes_codes="codes" not in before["pair"], parent_passes_pair=not before["pair"],
    )
    return report


def smoke_ok(raw):
    if "infra" in raw or len(raw["results"]) != 1:
        return False
    r = raw["results"][0]
    if "infra" in r or len(r["trials"]) != 1 or "infra" in r["trials"][0]:
        return False
    sample = r["trials"][0]["observations"]
    return (not sample["valid"]["diagnostics"] and sample["valid"]["types"] == {"value":"number"}
            and [d[0] for d in sample["mismatch"]["diagnostics"]] == [2322])
