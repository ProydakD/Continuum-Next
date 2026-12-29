"""Статическая сверка и однократная регистрация p02. Не выполняет код карточек."""
import argparse
import ast
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from capsule_check import response_hash
from p02_review import LAB, PRIVATE, PROBES, BRIDGE_REV, PROBE_REV, bound, script
from portable import TARGET, COORDINATES, check_registry, encode, require, sha


PLAN = "9855a3cc1bfa53882e13e716a5ce949b45bf0ec3a20a3e800aa917c24e183bc3"
PINNED = {
    "reg/probe-check.md": "3d2852aaddfc90af9bcf92b782efc026ce776226fb6ad76bcddb834a74d584c0",
    "export/hist02/cards.jsonl": "10c5540c952c847e6967b5263d90ad3347d743bb5201590b55c68f66389d281e",
    "private/locked-hist02/entries.jsonl": "950a0e8b3bbd7d7b0e681ddefc374d573f8a8cab0903f4429afc195f478f1ca4",
    "private/preflight/p02/all1/entries.jsonl": "950a0e8b3bbd7d7b0e681ddefc374d573f8a8cab0903f4429afc195f478f1ca4",
    "private/locked-hist02/metadata.jsonl": "dc434311d7776cc92a0ddebdfafa327a20940526a7000b4fb97eee8c7e20e549",
    "private/locked-hist02/gate.json": "1bb8ea85a087352f31e6310e074e54338c714bbc7e0a90e84630de5647117c1c",
    "evidence/probe-scope-p02-one/scope.jsonl": "01d67af34d479fae96d7ab83cf94d3695d0d00a999c515e86d79dcb90d264df2",
    "private/chronology_p02/primary.jsonl": "1790b4e159902c6d15a21a7e415ddaec337c13b29c116d3a0ea5c5a28b3816fa",
    "roles/probes_p02/accept.py": "281e1b25ae34e0e2d08801ba69cb3e8d4c60bd1dacb44740e98246cc5bc87142",
    "private/review_probes_p02/vectors.py": "5a2c8421dbd3aeab145667fdff9de16b98de31126ea58d7e5d8987283b518e08",
    "private/review_probes_p02/semantics.py": "e708b040354675b69b1ce5cdcfc2ff891320dc1fa462126deeb0814ed4bd3777",
}
KINDS = {"judge.py": "parse", "rule_judge.py": "rule", "projection_judge.py": "projection"}


def lines(path):
    return [json.loads(v) for v in (LAB / path).read_bytes().splitlines()]


def inputs(p):
    require(sha((HERE / "PLAN.md").read_bytes()) == PLAN, "protocol change")
    for path, digest in PINNED.items():
        require(sha((LAB / path).read_bytes()) == digest, "input drift: " + path)
    gate = json.loads((LAB / "private/locked-hist02/gate.json").read_bytes())
    require(gate["approved"] and gate["run"] == "hist02" and gate["project"] == "p02" and
            gate["horizon"] == 200 and not gate["missing"], "scope")
    manifest = p.fetch(PROBES / "revisions", PROBE_REV)
    require(manifest["bridge"] == BRIDGE_REV and
            manifest["chronology_sha256"] == PINNED["private/chronology_p02/primary.jsonl"], "revision")
    history = lines("private/chronology_p02/primary.jsonl")
    locked = lines("private/locked-hist02/entries.jsonl")
    meta = lines("private/locked-hist02/metadata.jsonl")
    released = lines("export/hist02/cards.jsonl")
    scope = lines("evidence/probe-scope-p02-one/scope.jsonl")
    require(len(locked) == 240 and len(history) == 200 and len(scope) == 40, "record count")
    require([h["step"] for h in history] == list(range(1, 201)), "history order")
    require(len({x["key"] for x in locked}) == 240, "unique key set")
    active = []
    history_kinds = Counter()
    sources = PINNED | {"bridge": BRIDGE_REV, "probes": PROBE_REV}
    for l, m, c in zip(locked, meta, released, strict=True):
        require(c["project"] == "p02" and c["run"] == "hist02" and c["admitted"], "admission")
        require(all(l[v] == c[v] for v in ("key", "stratum", "step", "slot", "ancestors", "pre_rev")),
                "export binding")
        require(m["card_hash"] == c["metadata"] and m["entry_hash"] == c["entry"] == sha(encode(l)) and
                all(m[v] == c[v] for v in ("task", "judge", "snapshot")) and
                sha(encode(m["visible"])) == c["visible"], "locked metadata")
        if c["slot"]:
            require(c["historical_or_authored"] == "authored_probe", "card origin")
            active.append((l, m, c))
            continue
        h = history[c["step"] - 1]
        require(h["id"] == c["key"] and h["contract"] == l["contract"] and
                h["task"] == c["task"] == sha(l["prompt"].encode()) and
                h["source_paths"] == l["source_paths"] and h["ok"], "main history")
        card = p.bridge._catalog()["cards"][h["id"]]
        require(card["judge"] == c["judge"], "historical judge")
        oracle = json.loads(p.bridge.read(json.loads(p.bridge.read(c["judge"]))["oracle"]))
        file = h["spec_kind"]
        require(file in KINDS and sha((LAB / "roles/field_p02" / file).read_bytes()) == oracle["code"],
                "historical criterion")
        sources["roles/field_p02/" + file] = oracle["code"]
        history_kinds[KINDS[file]] += 1
    require([(r["step"], r["slot"]) for _, _, r in active] == COORDINATES, "active order")
    return sources, history, active, scope, dict(history_kinds)


def bind_record(p, r, h, active, sc, spec):
    locked, meta, card = active
    k = r["step"]
    require(k == r["observed_step"] and r["key"] == locked["key"] == sc["key"], "active key")
    require(all(r[t] == card[t] for t in ("slot", "step", "task", "stratum", "judge")), "active metadata")
    require((k, r["slot"]) == (sc["step"], sc["slot"]), "scope record")
    base = h[k]["id"] if k < 200 else "after:" + h[-1]["id"]
    expected_rev = h[k]["pre_rev"] if k < 200 else h[-1]["next_rev"]
    require(r["base_key"] == locked["base_key"] == base and r["rev"] == locked["pre_rev"] == expected_rev,
            "historical position")
    require(sha(p.encode(meta["visible"])) == r["files"], "visible sources")
    require([a["step"] for a in r["ancestors"]] == locked["ancestors"], "active ancestry")
    require(len(r["ancestors"]) == int(r["stratum"] != "novel"), "anchor count")
    require(spec["ancestor"] == next((a["i"] for a in r["ancestors"]), None), "anchor identity")
    for a in r["ancestors"]:
        original = h[a["step"] - 1]
        require(all(a[v] == original[v] for v in ("id", "i", "contract", "task", "next_rev")), "contract")
        require(a["lag"] == card["age"] == k - a["step"] and
                (0 < a["lag"] < 10 if k == 10 else a["lag"] > 10), "lag")
    info = p.describe(r["key"])
    judge = p._bundle(r)
    require(spec["task"] == info["task"] and p.TARGET in info["allowed"] and
            len(spec["test"]) == r["checks"] == judge["checks"] == 5, "published requirement")
    require(judge["runtime"] == p.bridge._catalog()["runtime"], "runtime")
    original = ast.literal_eval(judge["script"].splitlines()[0].split(" = ", 1)[1])
    tests = [dict(sql=t["sql"], result=t["result"], args=t["args"]) for t in spec["test"]]
    require((PROBES / "accept.py").read_text("utf8") in original and
            repr((spec["name"], tests, spec["dialect"])) in original, "primary acceptance script")
    for witness, name in zip(sc["scope"], ("reference", "alternate"), strict=True):
        require(witness["label"] == name and witness["scope_ok"] and
                witness["files"] == witness["hunks"] == 1 and witness["visible"] == card["visible"] and
                witness["lines"] == len(spec["solutions"][name].splitlines()), "scope")
    return info


def anchors(files):
    pattern = re.compile(r"""\b(?:type\s*=\s*['"]([a-z_]+)['"]|def ([a-z_]+)\s*\()""")
    found = defaultdict(list)
    for path, data in files.items():
        if not path.startswith("src/") or not path.endswith(".py"):
            continue
        for n, line in enumerate(data.decode().splitlines(), 1):
            for segment, func in pattern.findall(line):
                found[segment or func].append([path, n])
    return found


def witness(index, note, dialect):
    match = {}
    for symbol in note["witness"].split():
        sites = [s for s in index[symbol]
                 if s[0].endswith(("dialect_" + dialect + ".py", "dialect_ansi.py", "/segments/base.py"))]
        require(sites, "missing local symbol: " + symbol)
        match[symbol] = sites
    return match


STOP = set("a an and are as at be by each for from in is it of on or the this to with no "
           "that only other not all sql statement statements select query return inputs".split())


def tokens(text):
    return set(re.findall("[a-z]+", text.lower())) - STOP


def lexical(text, candidates):
    terms = tokens(text)
    best = None
    for ordinal, body in candidates:
        other = tokens(body)
        intersection = sorted(terms & other)
        ppm = round(len(intersection) * 1_000_000 / len(terms | other))
        if best is None or ppm > best["ppm"]:
            best = dict(index=ordinal, ppm=ppm, shared=intersection)
    return best


def comparison(specs, history, i, note, row):
    from semantics import core

    k = row["step"]
    prior, later = note["past"], note["future"]
    require(0 <= prior[0] <= k and ((k == 200 and later is None) or
            (k < 200 and (later == (0, 0) or k < later[0] <= 200))), "time boundary")
    if row["ancestors"]:
        require(prior[0] == row["ancestors"][0]["step"], "prior correspondence")
    body = core(specs[i-1])
    matches = {
        "earlier": lexical(body, ((h["step"], h["contract"]) for h in history[:k])),
        "later": lexical(body, ((h["step"], h["contract"]) for h in history[k:])),
        "probe_before": lexical(body, ((n, core(s)) for n, s in enumerate(specs, 1) if s["step"] < k)),
        "probe_after": lexical(body, ((n, core(s)) for n, s in enumerate(specs, 1) if s["step"] > k)),
        "probe_same": lexical(body, ((n, core(s)) for n, s in enumerate(specs, 1) if s["step"] == k and i != n)),
    }
    return matches


def shape(value):
    if type(value) is list:
        return "[" + ",".join(sorted(set(map(shape, value)))) + "]"
    return type(value).__name__


def stats(spec, proposal, files, info, primary, alt):
    from semantics import core, example_count

    body = core(spec)
    return dict(
        prompt_bytes=len(spec["task"].encode()), body_words=len(body.split()),
        body_sentences=len(re.findall(r"[.!?](?:\s|$)", body)),
        extra_args=len(spec["test"][0]["args"]),
        visible_files=len(files), visible_bytes=sum(map(len, files.values())), editable=len(info["allowed"]),
        reference_files=1, reference_add=len(primary.splitlines()), reference_delete=0,
        reference_bytes=len(primary.encode()), alternative_files=1, alternative_add=len(alt.splitlines()),
        alternative_delete=0, alternative_bytes=len(alt.encode()),
        primary_cases=len(spec["test"]), primary_unique_sql=len({t["sql"] for t in spec["test"]}),
        primary_nonexample=len(spec["test"]) - example_count(spec),
        primary_input_bytes=sum(len(t["sql"].encode()) for t in spec["test"]),
        extra_cases=len(proposal["cases"]),
        extra_input_bytes=sum(len(t["sql"].encode()) for t in proposal["cases"]))


def construct(p, row, spec, proposal, note, body, locations, neighbors, known_sql):
    from semantics import example_count

    ref = spec["solutions"]["reference"]
    alt = spec["solutions"]["alternate"]
    old = spec["solutions"]["wrong"]
    require(ref.count(proposal["before"]) == 1, "mutation site")
    bad = ref.replace(proposal["before"], proposal["after"])
    require(bad not in spec["solutions"].values(), "distinct negative")
    edits = {"S": p.file_digest({})}
    for arm, text in (("R", ref), ("A", alt), ("M", bad), ("wrong", old)):
        require(text.startswith("\n\n") and text.endswith("\n"), "append format")
        replacement = body + text.encode()
        ast.parse(replacement.decode())
        edits[arm] = p.file_digest({p.TARGET: replacement})
    packet = dict(key=row["key"], method=spec["name"], dialect=spec["dialect"],
                  negative=bad, proposal={k: v for k, v in proposal.items() if k != "cases"},
                  cases=proposal["cases"], semantics=note,
                  witnesses=locations, neighbors=neighbors)
    code = script(packet)
    require(len(code.encode()) < 131072, "bridge envelope")
    ast.parse(code)
    private = encode(packet) + b"\n"
    checks = []
    overlap = 0
    for c in packet["cases"]:
        overlap += c["sql"] in known_sql
        known_sql.add(c["sql"])
        checks.append(dict(tag=c["tag"], expect=response_hash([c["sql"], c["args"]], c["result"])))
    public = dict(
        step=row["step"], slot=row["slot"], key_sha=sha(row["key"].encode()), task=row["task"],
        files=row["files"], judge=row["judge"], probes=sha(code.encode()), package=sha(private),
        wrong=edits.pop("wrong"), edits=edits, clear=proposal["scope"],
        basis="explicit-boundary" if proposal["limit"] else "explicit",
        cases=checks, primary=len(spec["test"]), shared=example_count(spec), new_overlap=overlap,
        prior_relatedness=note["past"][1], future_relatedness=note["future"][1] if note["future"] else None,
        lexical_ppm={k: v["ppm"] if v else None for k, v in neighbors.items()},
        surface_count=len(locations), historical_link=bool(row["ancestors"]))
    return public, private


def codebook(rows, bins, attr, values):
    translated = {v: i for i, v in enumerate(sorted(set(values)), 1)}
    bins[attr] = translated
    for row, value in zip(rows, values, strict=True):
        row[attr] = translated[value]


def reading(row, spec, history, note, proposal, sites, neighbors):
    text = [
        f"## {row['step']}/{row['slot']} — {row['stratum']} · {spec['name']}",
        "",
        "**Видимое требование.** " + spec["task"],
        "",
        "**Механизм.** " + " / ".join(note[k] for k in ("family", "mechanism", "action", "subject")),
        "",
        "**Польза и предел переноса.** " + note["gain"],
        "",
        "**Независимый путь.** " + note["route"],
        "",
        "**Сопоставление.** " + note["analogy"],
        "",
    ]
    for side in ("past", "future"):
        candidate = note[side]
        if candidate is None:
            detail = "За пределами горизонта."
        elif not candidate[0]:
            detail = "Содержательный аналог не установлен."
        else:
            detail = f"{candidate[0]} (сходство {candidate[1]}): " + history[candidate[0] - 1]["contract"]
        text.append("- " + side + ": " + detail)
    text.append("- Дополнительные ordinal (не порядок показа): " + ", ".join(map(str, note["peers"])))
    for k, nearest in neighbors.items():
        if nearest is not None:
            text.append(f"- Лексика {k}: {nearest['index']}, {nearest['ppm']} ppm, " +
                        ", ".join(nearest["shared"]))
    text.append("")
    text.append("Проверенные следы в текущих файлах (не доказательство достижимости всех ветвей):")
    for sym, found in sites.items():
        text.append("- " + sym + ": " + ", ".join(f"{p}:{n}" for p, n in found))
    text.extend(["", "**Новая ошибка.** " + proposal["flaw"], "",
                 "**Граница.** " + (proposal["limit"] or "Только явно описанные формы."), ""])
    return "\n".join(text) + "\n"

def assemble():
    p = bound()
    sources, history, active, scope, kinds = inputs(p)
    sys.path.insert(0, str(PRIVATE))
    from vectors import proposals
    from semantics import notes
    items = p.inventory()
    specs = [p.fetch(p.PRIVATE / "authored", r["authored"]) for r in items]
    require(set(proposals) == set(notes) == set(range(1, 41)), "private registration coverage")
    all_sql = [t["sql"] for spec in specs for t in spec["test"]]
    known_sql = set(all_sql)
    private = {}
    public = []
    bins = {}
    snapshots = {}
    report = "# p02 · закрытая предметная сверка до исполнения\n\n"
    for i, (row, spec, record, sc) in enumerate(zip(items, specs, active, scope, strict=True), 1):
        info = bind_record(p, row, history, record, sc, spec)
        require(i == row["ordinal"], "active ordinal")
        k = row["step"]
        if k not in snapshots:
            files = p.snapshot(row)
            snapshots[k] = (files, anchors(files))
        files, index = snapshots[k]
        require(p.file_digest(files) == row["files"] and
                record[2]["bytes"] == sum(map(len, files.values())) and
                record[2]["file_count"] == len(files), "fixed snapshot")
        require(all(("def " + spec["name"] + "(").encode() not in data for data in files.values()),
                "pre-existing method")
        locations = witness(index, notes[i], spec["dialect"])
        neighbors = comparison(specs, history, i, notes[i], row)
        report += reading(row, spec, history, notes[i], proposals[i], locations, neighbors)
        first = spec["solutions"]["reference"]
        second = spec["solutions"]["alternate"]
        summary, private_bytes = construct(p, row, spec, proposals[i], notes[i], files[p.TARGET],
                                           locations, neighbors, known_sql)
        summary["metrics"] = stats(spec, proposals[i], files, info, first, second)
        summary["class_reading"] = {
            "reuse": "carry", "revised": "overlay",
            "novel": "new", "unrelated": "neighbor",
        }[row["stratum"]]
        if i in (14, 29):
            summary["class_reading"] = "coupled"
        if i == 30:
            summary["class_reading"] = "alternate-link"
        summary["reference_scope_risk"] = i in (19, 23)
        public.append(summary)
        private[PRIVATE / ("case-%03d-%d.json" % (k, row["slot"]))] = private_bytes
    for attr in ("family", "mechanism", "action", "subject"):
        codebook(public, bins, attr, [notes[i][attr] for i in range(1, 41)])
    codebook(public, bins, "class", [r["stratum"] for r in items])
    codebook(public, bins, "dialect", [s["dialect"] for s in specs])
    codebook(public, bins, "shape", [shape(s["test"][0]["result"]) for s in specs])
    private[PRIVATE / "codes.json"] = encode(bins) + b"\n"
    sources["codes"] = sha(private[PRIVATE / "codes.json"])
    private[PRIVATE / "reading.md"] = report.rstrip().encode() + b"\n"
    sources["reading"] = sha(private[PRIVATE / "reading.md"])
    arm_kinds = Counter(KINDS[history[a["step"] - 1]["spec_kind"]] for r in items for a in r["ancestors"])
    overview = dict(
        historical_criteria=kinds, historical_anchor_criteria=dict(arm_kinds),
        historical_edited_target=sum(p.TARGET in h["source_paths"] for h in history),
        historical_source_count=dict(Counter(str(len(h["source_paths"])) for h in history)),
        primary_distinct_sql=len(set(all_sql)),
        primary_distinct_examples=len({s["test"][0]["sql"] for s in specs}),
        new_distinct_sql=len(known_sql) - len(set(all_sql)),
        code_access={str(k): [bool(look[name]) for name in ("iter_raw_seg", "raw_segments")]
                     for k, (_, look) in snapshots.items()})
    code = {name: sha((HERE / name).read_bytes()) for name in
            ("prepare.py", "portable.py", "p02_review.py", "capsule_check.py", "run.py", "secondary.py")}
    reg = dict(schema=1, sources=sources, code=code, plan=PLAN, attempts=2, calls=2,
               target=TARGET, overview=overview, rows=public)
    check_registry(reg)
    return reg, private


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("preview", "freeze", "verify"))
    args = parser.parse_args()
    reg, private = assemble()
    out = HERE / "REGISTER.json"
    if args.action == "freeze":
        require(not out.exists(), "already frozen")
        for path, content in private.items():
            if path.exists():
                require(path.read_bytes() == content, "private drift")
            else:
                with path.open("xb") as f:
                    f.write(content)
        reg["frozen_utc"] = datetime.now(timezone.utc).isoformat()
        with out.open("xb") as f:
            f.write(encode(reg) + b"\n")
    if args.action != "preview":
        recorded = out.read_bytes()
        reg["frozen_utc"] = json.loads(recorded)["frozen_utc"]
        require(recorded == encode(reg) + b"\n", "register drift")
        require(all(path.read_bytes() == raw for path, raw in private.items()), "private drift")
        print(reg["frozen_utc"], sha(recorded))
    print("active:", len(reg["rows"]), "cases:", sum(len(r["cases"]) for r in reg["rows"]))
    print(reg["overview"])


if __name__ == "__main__":
    main()
