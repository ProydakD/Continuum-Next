"""Регистрация целых независимых единиц. Не запускать повторный финал."""
from __future__ import annotations

import platform
from random import Random

from . import blocks, h, readers
from .codec import SCHEMA, digest, require, versions
from .uncertainty import BOOTSTRAP, REPLICATES

COUNTS = dict(smoke=2, open=8, selection=8, final=24)
AUTHORS = ["p1", "p2"]


def prereg():
    return dict(schema=SCHEMA, design="3.2", counts=COUNTS, episodes=32,
                revision="after V2: exact live evidence ID, independent H graph reader, "
                         "verify L demonstrations; historical actions replayed, no new model calls",
                populations="whole synthetic projects and four-world blocks; exploratory, not blinded",
                balance="shipping/returns equal, position by seed%2, paired common RNG, disjoint salts",
                exclusions="no v1/v2 worlds or bindings; normalise names, order and IDs within each design",
                holdout="new project and block; 12 final projects use a four-input graph not used in development",
                hypotheses=[
                    "III: relevant vs strong, one probe, justified solutions +0.10, no more errors; two-probe costs",
                    "II: H24 vs H0, last eight, >=0.20 saving on all new measurements, solved >=-0.02, errors <=0",
                    "I: R2 vs R1, fewer accepted errors, solved >=-0.02, no stale action or mass refusal"],
                familywise="fixed sequence III, II, I, stop confirmatory claims at first failed comparison; "
                           "pilot and all further comparisons descriptive",
                threshold="paired CI boundary, not point estimate; a degenerate bootstrap describes this finite "
                          "construction, not risk out of sample",
                price="1 - mean(new) / mean(base); no token/time conversion; refusals never solved",
                unit="block for III, project for I, II and pilot; one-sided zero upper=1-0.05**(1/n)",
                intervals=dict(method="paired percentile on entire units, sorted indices 249/9749",
                               seed=BOOTSTRAP, replicates=REPLICATES),
                failure="fail closed on any invalid challenge or incomplete audit; retain raw proposals; "
                        "no second answer after disclosure, restore only pending slots, count missing in denominator",
                ordering="all blocks then choose on selection only, matched readers, own and shared H; fixed unit IDs",
                choice="require all controls, complete valid safe plans, all two-probe, one-probe +10pp vs strong "
                       "and own off; rank hits desc, two-probe cost asc, public.evaluate calls asc, name asc. "
                       "One finalist max. No automatic application after any ungrounded acceptance.",
                limits=dict(probes=[1, 2], wall_seconds_per_call=2, worker_peak=8388608, max_answer=8192,
                            parallel_projects=4, model_calls=0),
                serialization="compact sorted JSON, UTF-8 LF, no nonfinite numbers; gzip optional",
                storage="strict 2.3.1; isolated temporary SQLite per branch, independent fresh worker per H question",
                changes="wrong scope or conflict -> RECHECK, valid new source requires new observations",
                python=platform.python_version(), versions=versions())


def unit_specs(split, salt):
    rng = Random(f"{SCHEMA}:{split}:{salt}")
    total = COUNTS[split]
    # Нижние два бита балансируют порядок пробы и положение прошлой оси, независимо от мира.
    specs = []
    for i in range(total):
        family = blocks.FAMILIES[i%2]
        seed = rng.randrange(1, 1 << 58) * 4 + (i // 2) % 4
        spec = dict(seed=seed, family=family, same_number=bool((i//2) % 2), draw=rng.getrandbits(52),
                    canonical=split == "open" and i == 0)
        long = h.project(rng.getrandbits(60), transfer=split == "final" and i%4 in (0, 3))
        ordinary = readers.example(rng.getrandbits(60))
        specs.append(dict(block=spec, reader=ordinary, history=long))
    return specs


def signatures(spec):
    sig = []
    for budget in (1, 2):
        worlds = blocks.make_block(spec["block"], budget)
        shape = blocks.verify_block(worlds)
        sig.append(digest(worlds))
    history = spec["history"]
    order = [(q["graph"], [(n["selector"], n["origins"], blocks.gen.signature(n["packet"]))
                           for n in q["nodes"]]) for q in history["questions"]]
    return dict(block=digest(shape), history=digest(order), reader=digest(spec["reader"]),
                world_hashes=sig, raw=digest(spec))


def plan(split, salt, prior=None):
    require(split in COUNTS and 5 <= len(salt) <= 128 and salt.isascii(), "invalid partition")
    specs = unit_specs(split, salt)
    fingerprints = [signatures(s) for s in specs]
    previous = [] if not prior else prior["used"]
    for field in ("block", "history", "reader"):
        keys = [r[field] for r in previous + fingerprints]
        require(len(keys) == len(set(keys)), "normalised duplicate: " + field)
    if split == "final":
        require(prior is not None and prior["reviewed"] and prior["choice"] in [None, *AUTHORS]
                and prior["version"] == digest(versions()) and len(previous) == 16, "no independent clearance")
    return dict(split=split, salt=salt, inputs=fingerprints, prior=prior, protocol=digest(prereg()),
                authors=([prior["choice"]] if prior["choice"] else []) if split == "final" else AUTHORS,
                files=versions(), input_hash=digest(specs)), specs
