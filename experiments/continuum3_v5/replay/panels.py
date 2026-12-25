"""Заранее определённые основные и дополнительные сравнения."""

import numpy as np

from .estimation import contrast, estimate, infer, support
from .io import same
from .receipts import MODELS

OTHER = (("ADAPTIVE", "FULL"), ("ADAPTIVE", "ONE"), ("FULL", "RAW"), ("FULL", "SQL"),
         ("FULL", "TXT_RULE"), ("ONE", "RAW"), ("RAW", "TXT"), ("TXT_RULE", "TXT"))


def summarize(units, metric, candidate, baseline):
    by_unit = contrast(units, candidate, baseline)
    a, b = [np.array([by_unit[p][side] for p in sorted(by_unit)]) for side in "ab"]
    return dict(n=len(units), effect=estimate(metric, a, b), descriptive95=support(metric, a, b, .025))


def synthetic_panels(study, units, detail, design):
    primary = {}
    descriptive = {}
    for metric, panel in units.items():
        candidate, baseline = design["metric"][metric]
        same(len(panel), design["n"], study, "projects")
        if study == "V":
            primary[metric] = panel
            for profile in ("32", "64", "128", "often", "rare", "read", "write"):
                subgroup = {p: row for p, row in panel.items()
                            if profile in map(str, detail["profiles"][p])}
                result = infer("V", subgroup, exploratory=True)
                descriptive[profile] = dict(effect=result["effect"], n=len(subgroup),
                                            bootstrap_sensitivity_only=result["bootstrap"])
        elif study == "IV":
            primary[metric] = contrast(panel, candidate + ":1", baseline + ":1")
            for row in primary[metric].values():
                row.update(candidate=candidate, baseline=baseline)
        else:
            primary[metric] = contrast(panel, candidate, baseline)
            for arm in sorted(next(iter(panel.values()))):
                if arm != candidate:
                    descriptive[f"{metric}/{arm}"] = summarize(panel, metric, candidate, arm)
    if study == "IV":
        for label, section in detail.pop("auxiliary").items():
            for arm in sorted(next(iter(section.values()))):
                if arm != "FULL:1":
                    descriptive[f"{label}/{arm}"] = summarize(section, "IV", "FULL:1", arm)
    return primary, descriptive


def open_panels(pilot, development):
    panels = {}
    for role in MODELS:
        base = "III-check-" + role
        b, a = pilot[role + "/III"], pilot[role + "/III_guard"]
        panels[base] = {"III": contrast(b, "ADAPTIVE", "TXT"), "III_guard": contrast(a, "ADAPTIVE", "ONE")}
        for x, y in OTHER:
            panels[f"{base}-{x}-{y}"] = {"III": contrast(b, x, y)}
        for split in ("dev", "check"):
            panel = development[f"{split}/{role}"]
            panels[f"VI-{split}-{role}"] = {"VI": contrast(panel, "FULL", "SQL")}
    return panels


def analysis(panels):
    return {name: {metric: infer(metric, units, exploratory="-" in name) for metric, units in group.items()}
            for name, group in panels.items()}
