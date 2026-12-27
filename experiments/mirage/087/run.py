import json
import sys
from itertools import combinations
from pathlib import Path
from string import Template
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.demo import scenario, export_scenario


def renderable(template, variables):
    try:
        template.substitute(variables)
        return True
    except KeyError:
        return False


def assess(packet, revoked):
    texts = {c["id"]: c["text"] for c in packet["claims"]}
    current = {c["id"]: c["state"] for c in packet["claims"]}
    errors = dict(frozen=0, old=0, variables=0)
    total = valid = 0
    for after, states in enumerate((packet["before"], current)):
        live = {k: texts[k] for k, v in states.items() if v == "supported"}
        for n in range(1, len(texts) + 1):
            for keys in combinations(texts, n):
                doc = Template("; ".join("${" + k + "}" for k in keys))
                frozen = Template(doc.substitute(texts))
                ok = not (after and revoked.intersection(keys))
                total += 1
                valid += ok
                errors["variables"] += renderable(doc, live) != ok
                errors["frozen"] += renderable(frozen, live) != ok
                errors["old"] += renderable(doc, texts) != ok
    return dict(total=total, valid=valid, errors=errors, final=current)


with TemporaryDirectory(dir=".") as scratch:
    root = Path(scratch)
    print(json.dumps({
        "clock": assess(scenario(root / "clock.db"), {"clock", "sla"}),
        "export": assess(export_scenario(root / "export.db"), {"count", "match"})
    }))
