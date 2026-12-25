"""Автономный аудит предложенных форм. Не заменяет независимую проверку oracle."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from .branches import BRANCHES, present
from .forms import TEXTS, compact, compatible, derive
from .plans import file_hash, read_lines, save, validate_blocks

PATTERNS = {
    "chronicle": (r"Замер (?P<id>\w+) \((?P<state>действует|отозван)\): в области (?P<scope>\w+) "
                  r"версии (?P<version>\w+) на входе (?P<input>\w+) получено (?P<value>\d+)\."),
    "register": (r"Вход (?P<input>\w+) дал (?P<value>\d+); область (?P<scope>\w+), "
                 r"версия (?P<version>\w+); замер (?P<id>\w+) (?P<state>действует|отозван)\."),
}


def decode_text(style, line):
    match = re.fullmatch(PATTERNS[style], line)
    if not match:
        raise ValueError(f"{style}: non-reversible text")
    row = match.groupdict()
    row["active"] = row.pop("state") == "действует"
    row["value"] = int(row["value"])
    return row


def check_view(view, style):
    facts = view["history"]
    snapshot = dict(history=facts, rule=derive(view), revision=len(facts) + sum(not f["active"] for f in facts))
    texts, audit = present(view, snapshot, snapshot, style)
    if ([decode_text(style, line) for line in texts["TXT"].splitlines()] != facts
            or not texts["TXT_RULE"].startswith(texts["TXT"] + "\nВывод на ревизии ")
            or json.loads(texts["RAW"]) != facts or json.loads(texts["FULL"]) != snapshot
            or texts["SQL"] != texts["FULL"] or texts["ADAPTIVE"] != texts[audit["choice"]]):
        raise ValueError("history representation mismatch")
    one, = json.loads(texts["ONE"])
    if (one not in facts or not compatible(view, one) or texts["EMPTY"] != "[]"
            or len(texts["NOISE"].encode()) != len(texts["RAW"].encode())
            or any(compatible(view, row) for row in json.loads(texts["NOISE"]))):
        raise ValueError("selection/control failure")
    return texts, audit


def preflight(source, out):
    rows = list(read_lines(source))
    blocks = validate_blocks(rows)
    counts, cells = Counter(), Counter()
    for row in rows:
        left, right = row["visible"]["mirrors"]
        private = row["private"]
        i = private["position"]
        old, new = left["history"][i], right["history"][i]
        changed = list(left["history"])
        changed[i] = dict(old, value=new["value"])
        if (dict(left, history=changed) != right or old == new
                or old["input"] != left["inputs"][private["component"]]
                or (old["value"] > new["value"]) != private["order"]):
            raise ValueError(f"unrelated mirror difference: {row['project']}")
        for index, view in enumerate((left, right)):
            rule = derive(view)
            probe = view["probes"].index(rule["probe"]) if rule else None
            cells[private["variant"], private["component"], i, private["order"],
                  view["domain"], index, probe] += 1
            if any(r["input"] == old["input"] and r["scope"] == view["scope"]
                   and r["version"] != view["version"] and r["active"] for r in view["history"]):
                counts["similar_wrong_version_mirrors"] += 1
        for style in TEXTS:
            forms, audit = check_view(left, style)
            twin, other = check_view(right, style)
            if audit != other or any(forms[b] != twin[b] for b in ("NOISE", "EMPTY")):
                raise ValueError("routing/selection leaked value")
            for name in BRANCHES:
                changed_value_visible = old["id"] in audit["visible_ids"][name]
                if (forms[name] != twin[name]) != changed_value_visible:
                    raise ValueError(f"unexpected signal in {name}")
            counts[style + ":identical_bodies:" + audit["choice"]] += 1
            counts[style + ":ONE_sees_change"] += forms["ONE"] != twin["ONE"]
            counts[style + ":verified_views"] += 2
    out.mkdir(parents=True, exist_ok=False)
    keys = ("variant", "component", "position", "order", "domain", "mirror", "derived_index")
    save(out / "cross.jsonl", (dict(zip(keys, key, strict=True), n=n) for key, n in cells.items()))
    report = dict(source_sha256=file_hash(source), blocks=blocks, projects=len(rows), grid=130 * blocks,
                  mirrors=2 * len(rows), counters=dict(counts), preflight_only=True,
                  network_calls=0, journal_calls=0, cross_sha256=file_hash(out / "cross.jsonl"))
    save(out / "preflight.json", [report])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print(compact(preflight(args.source, args.out)))
