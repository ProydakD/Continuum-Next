"""Closed second opinion for already locked answers. Run in a dedicated Python -B process."""
from p05_scope import HERE, demand, digest, locked, read, sha, verified
from registration import CATALOG, resolve
from selection import MASK, compute
from checks import observe


def _selection():
    manifest = (HERE / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    hashes = {path: h for h, path in (line.split("  ", 1) for line in manifest)}
    verified(CATALOG, hashes[CATALOG.name])
    verified(MASK, hashes[MASK.name])
    mask, _, _, _ = compute()
    demand(mask == read(MASK), "computed mask differs from sealed mask")
    return mask


def steps(*, assertions_only=False):
    """Return {one_based_step: bridge_key}; never include an unselected case."""
    mask = _selection()
    pool = locked()
    selected = {}
    for row in mask["selected"]:
        if assertions_only and not row["assertions_only"]:
            continue
        entry = pool[row["step"]-1]
        demand(entry["step"] == row["step"] and sha(entry["key"].encode()) == row["key_sha"],
               "wrong p05 enrollment")
        selected[row["step"]] = entry["key"]
    return selected


def assess(key, edits):
    """Run exactly one bridge.verify_cases for one eligible key and dict[str, bytes] of edits."""
    mask = _selection()
    if not isinstance(key, str):
        raise KeyError("key not in the strict p05 sample")
    selected = {row["key_sha"]: row for row in mask["selected"]}.get(sha(key.encode()))
    if selected is None:
        raise KeyError("key not in the strict p05 sample")
    step = selected["step"]
    entry = locked()[step-1]
    demand(entry["key"] == key, "wrong bridge key")
    frozen, = [s for s in read(CATALOG)["sample"] if s["step"] == step]
    spec = resolve(frozen, entry)
    demand(digest(spec["cases"]) == selected["probes"], "probe binding changed")
    result = observe(key, edits, spec["cases"])
    return dict(step=step, mask=sha(MASK.read_bytes()), registration=mask["registration"],
                probes=selected["probes"], assertions_only=selected["assertions_only"], **result)
