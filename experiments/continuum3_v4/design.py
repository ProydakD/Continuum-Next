"""План, закрепление кода и проверка установленного снимка. Никаких запросов."""
from pathlib import Path
from statistics import NormalDist

from .evidence import digest, file_hash, read, require

HERE = Path(__file__).resolve().parent
LIMITS = dict(requests=208, input_tokens=4_000_000, output_tokens=851_968, seconds=25000, usd=9)
MODEL = dict(model="gpt-5.4-mini-2026-03-17", effort="xhigh", max_output_tokens=4096,
             input_usd_per_million=.75, cached_usd_per_million=.075, output_usd_per_million=4.5,
             transport="api", tariff_url="https://developers.openai.com/api/docs/models/gpt-5.4-mini",
             tariff_date="2026-12-24", overhead=1024, timeout_seconds=120, margin_percent=25)
SEEDS = dict(open=41224, check=53224)
SIZES = dict(I=128, II=26, III=24, IV=384, V=320)
PREFLIGHT = dict(I=2, II=26, III=2, IV=2, V=4)
BOOTSTRAP = dict(seed=27705411, draws=10000, alpha=.05, gates=8)
# endpoint -> direction, treatment, control, measure, threshold, planning SD
ENDPOINTS = {
    "I": ("I", "FULL", "INDEX", "binary", .05, .1**.5),
    "II": ("II", "FULL", "TXT", "binary", .10, .25**.5),
    "III": ("III", "FULL", "GUARD", "saving", .20, .15),
    "III-quality": ("III", "FULL", "GUARD", "quality", -.02, .02),
    "IV": ("IV", "ADAPT", "WINDOW32", "changed", .02, .035),
    "IV-stable": ("IV", "ADAPT", "WINDOW32", "stable", -.02, .035),
    "V": ("V", "FULL", "DONOR", "binary", .10, .25**.5),
    "V-empty": ("V", "FULL", "EMPTY", "binary", 0., .25**.5),
}


def code_hashes():
    return {f.name: file_hash(f) for f in HERE.iterdir() if f.suffix in (".py", ".json", ".md")}


def core_identity():
    import continuum_next
    path = HERE / "core.json"
    contract = read(path)
    installed = Path(continuum_next.__file__).resolve().parent
    found = {f.relative_to(installed.parent).as_posix(): file_hash(f) for f in installed.rglob("*.py")}
    require(found == contract["modules"] and contract["version"] == "2.7.1", "wrong installed core")
    return file_hash(path)


def design(phase):
    sizes = SIZES if phase == "final" else PREFLIGHT
    endpoints = {}
    z = NormalDist().inv_cdf(1 - BOOTSTRAP["alpha"] / (2 * BOOTSTRAP["gates"]))
    for label, (direction, arm, base, measure, threshold, sd) in ENDPOINTS.items():
        n = sizes[direction]
        units = max(n // 8, 1) if direction == "IV" else n
        independent = "balanced block of 8" if direction == "IV" else "whole project"
        endpoints[label] = dict(
            claim=f"{measure} {arm} vs {base}", numerator={
                "binary": "joint successes (II: opposite pair; V: all three subworlds)",
                "saving": "sum control cost minus sum arm cost, including recovery",
                "quality": "solved allowed steps", "changed": "eligible solved in 7 changed cells area 0, steps s..s+63",
                "stable": "eligible solved in cell 000 area 0, steps s..s+63"}[measure],
            denominator={"binary": "all projects", "saving": "sum control cost",
                         "quality": "all eligible steps across projects", "changed": "eligible by cell; equal cell means then equal project means",
                         "stable": "eligible in stable window; equal project means"}[measure],
            statistic=measure, n=n, units=units, unit=independent, direction=direction, arm=arm,
            decision_scale="fraction (not percent)", mde_scope="excess above minimum, planning normal approximation",
            baseline=base, minimum=threshold, strict=label == "V-empty", assumed_sd=sd,
            mde80_approx=(z + NormalDist().inv_cdf(.8)) * sd / units**.5)
    return dict(protocol="continuum.transfer/4", phase=phase, sizes=sizes, endpoints=endpoints,
                code=code_hashes(), core=core_identity(), limits=LIMITS, reader=MODEL,
                isolation="independent Responses API, no tools, store=false, service_tier=default; shared development filesystem",
                controls="no phase pooling; all worlds synthetic; one run; no seed choice by effect",
                pilot_missing="incomplete/excluded/missing fail, no verdict even if queue COMPLETE",
                timeout="120 seconds per API attempt, no retry; before receiving known rejection or receipt unknown spend stops queue",
                budgets=dict(I="all released facts; diagnostics +0 or +1; separate recovery +1",
                             II="1 offered probe, 2 mirrored worlds, 5 forms, no repeats",
                             III="512 own x4; 5 shared prefixes charged once; diagnostic branches separate",
                             IV="4 policies x8 x128; same rights and audit schedule",
                             V="one local probe for each variant unless prohibited; source paid"),
                inference=dict(**BOOTSTRAP, method="paired percentile; simultaneous Bonferroni, two-sided",
                               binary="exact two-sided McNemar; zero discordance: widen both sides by 1 - (tail alpha) ** (1 / units)",
                               missing="all assigned; no success imputed; show best/worst for II; no effect decision for incomplete model series or any technical missing",
                               blocks="IV groups of eight; conditional on fixed position plan for II and fixed routes for V",
                               gate="all applicable endpoints; no increased accepted errors III; zero accepted errors/prohibited actions ADAPT; II exploratory",
                               stop="fixed count; no interim tests; invalid inputs stop; replay only interrupted local units; unknown charge locks API"))


def require_pinned(plan, seal=None):
    if seal:
        require(digest(plan) == seal, "wrong preregistration digest")
    require(plan["phase"] in ("open", "check", "final") and plan == design(plan["phase"]),
            "configuration, contract, sources or installed core changed")
