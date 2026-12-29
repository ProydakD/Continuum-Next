"""Статическая привязка всех 40 позиций. Не запускает JavaScript, bridge или код авторов проб."""
import argparse
import ast
import json
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import secondary  # noqa: E402

p = secondary.p
LAB, SECRET = secondary.LAB, secondary.SECRET
PUBLIC = "roles/probes_p05/"
AUTHOR = "private/probes_p05/v2/"
SRC = AUTHOR + "sources/"
CHRON = "private/chronology_p05/"
LOCK = "private/locked-hist05/"
PREFLIGHT = "private/preflight/p05/all1/"
SCOPE = "evidence/probe-scope-p05-one/"
MANIFEST = "26f59f61c311b1dff2c14af862cb28cfbf0c8573deb127e95e28da7288c98c19"
PLAN = "43c3f0ba4c5dd50104ff82449c29ce6bc16ec92c1a558389278d53ab1ab2f461"
PUBLIC_FILES = ["PLAN.md", "portable.py", "prepare.py", "secondary.py", "trials.py",
                "comparison.jsonl", "register.jsonl", "pairing.json", "annotations.jsonl", "selftest.py"]


def read_lab(relative, expected=None):
    f = LAB / relative
    p.require(f.resolve().is_relative_to(LAB), "outside lab")
    body = f.read_bytes()
    if expected is not None:
        p.require(p.sha(body) == expected, "source changed: " + relative)
    LAB_HASHES[relative] = p.sha(body)
    return body


def jsonl(body):
    return [json.loads(line) for line in body.splitlines()]


def read_private(relative):
    body = (SECRET / relative).read_bytes()
    PRIVATE_HASHES[relative] = p.sha(body)
    return jsonl(body)


def output(path, body, mode):
    if mode == "seal":
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as file:
            file.write(body)
    elif mode == "check":
        p.require(path.read_bytes() == body, "replay mismatch: " + path.name)
    if SECRET in path.parents:
        PRIVATE_HASHES[path.relative_to(SECRET).as_posix()] = p.sha(body)


def material():
    p.require(read_lab(PUBLIC + "ACTIVE") == b"v2\n", "wrong active version")
    m = json.loads(read_lab(PUBLIC + "v2/manifest.json", MANIFEST))
    p.require(m["length"] == 200 and not m["out_of_range"] and m["version"] == "v2", "coverage")
    for name, digest in m["bridge"].items():
        read_lab("roles/bridge_p05/" + name, digest)
    read_lab(PUBLIC + "probes.py", m["verification"]["probes.py"])
    p.require(read_lab(PUBLIC + "v2/catalog.sha256").decode().strip() == m["catalog"], "catalog pointer")
    locked = json.loads(read_lab("roles/bridge_p05/lock.json", m["release"]))
    p.require(locked["release"] == "v5", "wrong bridge release")
    index = json.loads(read_lab("private/bridge_p05/v5/index.json", locked["index"]))
    catalog = json.loads(read_lab(AUTHOR + "catalog.json", m["catalog"]))
    active = sorted(catalog.values(), key=p.identity)
    inv = jsonl(read_lab(PUBLIC + "v2/inventory.jsonl", m["inventory"]))
    p.require(list(map(p.identity, active)) == list(map(p.identity, inv)) == p.SLOTS, "active coordinates")
    links = jsonl(read_lab(CHRON + "diagnostic-links.jsonl", m["chronology"]["links"]))
    snaps = jsonl(read_lab(CHRON + "diagnostic-snapshots.jsonl", m["chronology"]["snapshots"]))
    order = jsonl(read_lab(CHRON + "diagnostic.jsonl", m["order"]))
    history = jsonl(read_lab(PUBLIC + "v2/history.jsonl", m["history"]))
    gate = json.loads(read_lab(LOCK + "gate.json"))
    p.require(gate["project"] == "p05" and gate["run"] == "hist05" and gate["approved"] and
              gate["probes"] == list(p.STEPS) and gate["horizon"] == 200, "wrong study")
    scope_info = json.loads(read_lab(SCOPE + "summary.json"))
    scope = jsonl(read_lab(SCOPE + "scope.jsonl", scope_info["source"]))
    start = json.loads(read_lab(SCOPE + "start.json"))["inputs"]["inputs"]
    locked_rows = read_lab(LOCK + "entries.jsonl")
    p.require(read_lab(PREFLIGHT + "entries.jsonl", start["entries.jsonl"]) == locked_rows, "different entries")
    measurements = jsonl(read_lab(PREFLIGHT + "measurements.jsonl", start["measurements.jsonl"]))
    metadata = jsonl(read_lab(LOCK + "metadata.jsonl"))
    cards = jsonl(read_lab("export/hist05/cards.jsonl"))
    entries = jsonl(locked_rows)
    p.require(len(entries) == 240, "wrong horizon")
    historical = [x for x in entries if x["slot"] == 0]
    p.require(len(historical) == 200, "history size")
    for i, (e, l, o, h) in enumerate(zip(historical, links, order, history, strict=True), 1):
        p.require(e["step"] == l["step"] == h["step"] == i and e["key"] == o["id"] == l["id"] == h["id"]
                  and e["contract"] == l["guarantee"] == h["guarantee"]
                  and l["rule"] == h["rule"] and e["issue"] == l["issue"] == h["issue"],
                  "historical sequence")
    rows = []
    for e, card, meta, meas in zip(entries, cards, metadata, measurements, strict=True):
        p.require(e["key"] == card["key"] == meas["key"] and card["project"] == "p05" and card["run"] == "hist05"
                  and p.identity(e) == p.identity(card) == p.identity(meas), "card order")
        if not e["slot"]:
            continue
        p.require(card["admitted"] and card["historical_or_authored"] == "authored_probe", "not admitted")
        p.require(card["entry"] == meta["entry_hash"] == p.sha(p.raw(e)) and
                  card["metadata"] == meta["card_hash"] == meas["card_hash"], "locked metadata")
        p.require(card["visible"] == meas["visible"] == p.sha(p.raw(meta["visible"])) and
                  card["file_count"] == meas["files"] == len(meta["visible"]), "visible metadata")
        p.require(all(card[k] == meta[k] == meas[k] for k in ("snapshot", "judge", "task")), "binding")
        rows.append((e, card, meta))
    verified = [x[0] for x in rows]
    p.require(list(map(p.identity, verified)) == p.SLOTS and len({x["key"] for x in verified}) == 40,
              "wrong active subset")
    for x, iv, pr, (e, card, meta) in zip(active, inv, scope, rows, strict=True):
        key = x["key"]
        coordinates = p.identity(x)
        p.require(catalog[key] == x and e["key"] == iv["key"] == pr["key"] == key and
                  p.identity(pr) == coordinates and x["step"] == x["bound_step"], "active key")
        snap = next(s for s in snaps if s["k"] == x["step"])
        p.require(x["base_key"] == e["base_key"] == snap["source_key"] and
                  x["pre_rev"] == card["pre_rev"] == e["pre_rev"] == snap["rev"], "snapshot")
        p.require(x["visible"] == p.sha(p.encode(meta["visible"])) and
                  card["provenance"] == e["proof"] and x["stratum"] == card["stratum"] == e["stratum"],
                  "inconsistent entry")
        p.require(x["ancestor"] == iv["ancestor"] and e["ancestors"] == card["ancestors"] ==
                  ([x["ancestor"]["step"]] if x["ancestor"] else []), "ancestry")
        p.require(x["relation"] == e["link"] and x["engine"] == m["bridge"], "relation or engine mismatch")
        if a := x["ancestor"]:
            previous = history[a["step"] - 1]
            p.require(all(a[k] == previous[k] for k in previous) and
                      a["distance"] == x["step"] - a["step"] == card["age"], "historical link")
        p.require(p.sha(x["task"].encode()) == iv["task"] == card["task"], "different requirement")
        judge = p.sha(p.encode(dict(cases=x["cases"], verification=m["verification"]["probes.py"],
                                    bridge=x["engine"], environment=x["environment"], snapshot=x["visible"])))
        p.require(x["judge"] == card["judge"] == judge == iv["judge"], "wrong original judge")
        p.require(len(pr["scope"]) == 2 and all(r["scope_ok"] and r["visible"] == card["visible"] and
                  r["files"] == 1 for r in pr["scope"]), "witness scope")
    for name, digest in m["witness_code"].items():
        read_lab(SRC + name, digest)
    return active, rows, scope, history, index


def sources():
    """Разобрать только литералы из авторской регистрации; не импортировать её код."""
    expr = ast.parse(read_lab(SRC + "variants.py"))
    template, = [v.value for v in ast.walk(expr) if isinstance(v, ast.Constant)
                 and isinstance(v.value, str) and "LOGIC" in v.value and "VISIT" in v.value]
    visit, = [node for node in ast.walk(expr) if isinstance(node, ast.IfExp)]
    styles = [ast.literal_eval(visit.orelse), ast.literal_eval(visit.body)]
    definitions = {}
    for step in p.STEPS:
        source = ast.parse(read_lab(SRC + f"s{step}.py"))
        for node in source.body:
            if not isinstance(node, ast.Expr):
                continue
            args = [ast.literal_eval(arg) for arg in node.value.args[:9]]
            s, slot, rule, mode, _, _, core, kinds, pattern = args
            prefix, rest = pattern.split("«")
            options, suffix = rest.split("»")
            codes = [prefix + logic + suffix for logic in options.split("¦")]
            p.require(len(codes) == 3 and s == step, "witness choices")
            definitions[(step, slot)] = (rule, mode, core, kinds.split(), codes, options.split("¦"))
    p.require(sorted(definitions) == p.SLOTS, "missing source")
    return template, styles, definitions


def wire_cases(spec, item):
    old_cases = spec["cases"]
    p.require(len(old_cases) == 14 and len(item["x"]) == 6 and
              len(item["legacy"]) == 1 + (spec["slot"] in (5, 6)), "case count")
    result = []

    def address(rule, code, options):
        settings = {"module": True} if "export " in code or "import " in code else {}
        return {"rule": rule, "code": code, "opts": options, "settings": settings}

    for tag, text in zip(p.TAGS[:6], item["x"], strict=True):
        marks = []
        code, *tails = text.split("§")
        for tail in tails:
            offset = len(code.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2
            marks.append([1 + code.count("\n"), spec["column_base"] + offset])
            code += tail
        result.append(dict(tag=tag, count=len(marks), positions=marks,
                           input=address(spec["rule"], code, [spec["mode"]])))
    for idx, (good, bad, *opts) in enumerate(item["legacy"]):
        rule = spec["ancestor"]["rule"] if idx else spec["rule"]
        for count, code in enumerate([good, bad]):
            result.append(dict(tag="neighbor" if idx else "legacy", count=count, input=address(rule, code, opts)))
    old = {x["input"]["code"] for x in old_cases}
    new = {x["input"]["code"] for x in result}
    p.require(len(new) == len(result) and old.isdisjoint(new), "duplicate input")
    return result


def code_edits(template, styles, definition, spec, item, source):
    rule, mode, core, kinds, codes, choices = definition
    p.require(rule == spec["rule"] and mode == spec["mode"] and core in spec["task"], "witness binding")
    before, after = item["mut"]
    ref, alt, wrong = codes
    p.require(ref.count(before) == 1, "wrong mutation site")
    mutant = ref.replace(before, after)
    p.require(mutant not in codes, "not a new mutant")
    witness = {}
    for arm, logic in zip(("R", "A", "W", "M"), [ref, alt, wrong, mutant], strict=True):
        addon = template.replace("MODE", json.dumps(mode)).replace("LOGIC", logic)
        addon = addon.replace("VISIT", styles[int(arm == "A")]).replace("KINDS", json.dumps(kinds))
        witness[arm] = source + addon.encode()
    return witness


def metrics(spec, item, note, definition, addr, files, witness, src, tests, scope, history):
    step, slot = p.identity(spec)
    _, _, core, kinds, (ref, alt, _), choices = definition
    files_same_rule = [r["step"] for r in history if r["rule"] == spec["rule"]]
    prior = [n for n in files_same_rule if n <= step]
    later = [n for n in files_same_rule if n > step]
    p.require(all(0 < n <= step for n in note["near_before"]) and
              all(step < n <= 200 for n in note["near_after"]), "comparison horizon")
    p.require(not (spec["slot"] > 6 and prior), "same rule in novel prefix")
    cases = spec["cases"]
    fresh = [x["positions"] for x in cases if "positions" in x]
    legacy = [x for x in cases if "count" in x]
    p.require(len(fresh) == 10 and len(legacy) == 4, "primary shape")
    src_lines, test_lines = src.splitlines(), tests.splitlines()
    p.require(all(1 <= n <= len(src_lines) for n in note["code_ref"]) and
              all(1 <= n <= len(test_lines) for n in note["test_ref"]), "line anchor")
    result = dict(note, key_sha=p.sha(spec["key"].encode()), stratum=spec["stratum"], ancestor=addr["ancestors"],
                  age=addr["age"], visible_files=len(files),
                  editable=sum(x.startswith("lib/") and x.endswith((".js", ".cjs")) for x in files),
                  target_lines=len(src_lines), test_lines=len(test_lines), task_bytes=len(spec["task"].encode()),
                  core_bytes=len(core.encode()), core_words=len(core.split()), node_kinds=len(kinds),
                  facets=len(item["facets"]), exceptions=len(item["exceptions"]),
                  positive=sum(bool(x) for x in fresh), multi=sum(len(x) > 1 for x in fresh),
                  original_code_bytes=sum(len(v["input"]["code"].encode()) for v in cases[:10]),
                  old_checks=len(legacy), neighbor_checks=sum(v["input"]["rule"] != spec["rule"] for v in legacy),
                  before=len(prior), after=len(later), same_rule_before=prior, same_rule_after=later,
                  logic_bytes=len(ref.encode()), alt_logic_bytes=len(alt.encode()),
                  logic_difference=len(choices[0].encode()), alternative_difference=len(choices[1].encode()))
    for arm, label, prefix in (("R", "reference", "ref"), ("A", "alternative", "alt")):
        scope_item, = [v for v in scope["scope"] if v["label"] == label]
        output = witness[arm]
        p.require(src.endswith(b"\n") and output.startswith(src), "not an appended change")
        added = output[len(src):]
        p.require(len(added.splitlines()) == scope_item["lines"], "scope mismatch")
        result[prefix + "_files"] = scope_item["files"]
        result[prefix + "_add"] = len(added.splitlines())
        result[prefix + "_del"] = 0
        result[prefix + "_bytes"] = len(added)
    return result


def compile_all(mode):
    p.require(p.sha((HERE / "PLAN.md").read_bytes()) == PLAN, "different plan")
    read_lab("reg/probe-check.md", "3d2852aaddfc90af9bcf92b782efc026ce776226fb6ad76bcddb834a74d584c0")
    active, rows, scope, history, index = material()
    template, styles, definitions = sources()
    candidates = [x for step in p.STEPS for x in read_private(f"set{step}.jsonl")]
    notes = jsonl((HERE / "annotations.jsonl").read_bytes())
    registered = []
    comparison = []
    last = None
    with zipfile.ZipFile(LAB / "private/bridge_p05/v5/bundle.zip") as archive:
        for spec, (_, card, meta), sc, item, note in zip(active, rows, scope, candidates, notes, strict=True):
            step, slot = ident = p.identity(spec)
            p.require(ident == p.identity(item) == p.identity(note), "annotation order")
            key_sha = p.sha(spec["key"].encode())
            base, rev = spec["base_key"], spec["pre_rev"]
            old = index["cards"][base.removeprefix("after:")]
            p.require(rev == old["next_rev" if base.startswith("after:") else "pre_rev"], "base revision")
            if last != step:
                listing = archive.read(rev)
                p.require(p.sha(listing) == index["snapshots"][rev]["sha"] == spec["visible"], "snapshot index")
                files = json.loads(listing)
                for digest in set(files.values()):
                    p.require(p.sha(archive.read(digest)) == digest, "visible content")
                last = step
            p.require(files == meta["visible"], "different files")
            target = "lib/rules/" + spec["rule"] + ".js"
            src = archive.read(files[target])
            tests = archive.read(files["tests/" + target])
            definition = definitions[ident]
            witness = code_edits(template, styles, definition, spec, item, src)
            digests = {a: p.sha(p.encode({target: p.sha(body)})) for a, body in witness.items()}
            digests["S"] = p.sha(p.encode({}))
            for label, code in zip(("parent", "reference", "alternative", "wrong"), "SRAW", strict=True):
                p.require(spec["witnesses"][label] == digests[code], "wrong original witness")
            p.require(len(set(digests.values())) == 5, "arm collision")
            for arm in "RAM":
                output(SECRET / "edits" / f"{key_sha}-{arm}.json",
                       p.encode({target: witness[arm][len(src):].decode("utf8")}), mode)
            cases = wire_cases(spec, item)
            pack = p.encode(dict(key_sha=key_sha, base_key=base, pre_rev=rev, cases=cases))
            wire = p.encode(dict(major=old["major"], cases=[c["input"] for c in cases]))
            output(SECRET / "packs" / (key_sha + ".json"), pack, mode)
            recorded = dict(step=step, slot=slot, key_sha=key_sha, task=card["task"], entry=card["entry"],
                            judge=spec["judge"], original=dict(cases=len(spec["cases"])), visible=spec["visible"],
                            snapshot=card["snapshot"], runtime=old["runtime"], clear=item["clear"],
                            boundary=p.sha(p.encode(item)), probes=p.sha(pack), wire=p.sha(wire),
                            targets=secondary.targets(cases), wrong=digests.pop("W"), edits=dict(digests, P=digests["M"]),
                            expect=dict(S=item["s"], M=item["m"], P=item["old"], R="pass", A="pass"))
            registered.append(recorded)
            comparison.append(metrics(spec, item, note, definition, card, files, witness, src, tests, sc, history))
    for name, records in (("comparison.jsonl", comparison), ("register.jsonl", registered)):
        body = b"".join(map(p.encode, records))
        if mode == "draft":
            output(SECRET / ("draft-" + name), body, "seal")
        else:
            output(HERE / name, body, mode)
    if mode != "draft":
        public = {name: p.sha((HERE / name).read_bytes()) for name in PUBLIC_FILES}
        seal = p.encode(dict(version=1, project="p05", rounds=2, arms=p.ARMS,
                             public=public, lab=LAB_HASHES, private=PRIVATE_HASHES))
        output(HERE / "seal.json", seal, mode)
        p.register()
        print("seal", p.sha(seal))
    print(mode, len(registered), "positions;", sum(len(v["targets"]) for v in registered), "new cases")


LAB_HASHES, PRIVATE_HASHES = {}, {}
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["draft", "seal", "check"])
    compile_all(parser.parse_args().mode)
