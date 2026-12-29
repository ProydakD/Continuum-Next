"""Assemble the compiler slice, immutable case identities and closed checks.

Inputs are read only as bytes. Only private/field_r11 contains task text and test data.
"""
import json
from pathlib import PurePosixPath
import re
import sys
from common import (
    HERE, PRIVATE, BASELINES, COMPILER, TOPIC, batch, check_path, encode, fixtures, git, lines,
    public_key, read, registered, save, series, sha
)
from screen import bridge

sys.path.insert(0, str(PRIVATE))
from controls import plan

LIMIT = 60
HOLD = {
    21: "emit_declaration_only",
    37: "ambient_console_on_large_mixed_fixture",
    43: "fixture_retains_reported_diagnostics",
}
CAVEATS = {
    11: "changed_example_indirect_no_new_expression",
    14: "adjacent_contract_to_rank_20",
    19: "only_local_jsx_pair_not_related_framework_snapshots",
    20: "adjacent_contract_to_rank_14",
    49: "identifier_predicate_not_in_snapshot",
}
GEN = "diagnosticInformationMap.generated.ts"
CONFIG = COMPILER + "tsconfig.json"
DIAG = COMPILER + "diagnosticMessages.json"
LIBS = {"src/lib/es5.d.ts", "src/lib/decorators.d.ts", "src/lib/decorators.legacy.d.ts"}
EXCLUDE = {"tsc.ts", "executeCommandLine.ts"}
BOOT = read(HERE / "bootstrap.json")


def tree(rev):
    raw = git("ls-tree", "-r", "-z", "--full-tree", rev, "--", "LICENSE.txt", "package.json", "src/compiler", *sorted(LIBS))
    entries = {}
    for value in raw.split(b"\0"):
        if not value:
            continue
        meta, name = value.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        path = check_path(name.decode())
        if path not in LIBS | {"LICENSE.txt", "package.json", CONFIG, DIAG}:
            if not (path.startswith(COMPILER) and path.endswith(".ts") and PurePosixPath(path).name not in EXCLUDE):
                continue
        assert mode == "100644" and kind == "blob"
        entries[path] = oid
    return entries


def materialize(entries):
    blobs = batch(entries.values(), True)
    return {path: blobs[oid] for path, oid in entries.items()}


def compiler_view(c):
    entries = tree(c["pre_rev"])
    config = batch([entries[CONFIG]], True)[entries[CONFIG]].decode("utf-8-sig")
    config = json.loads(re.sub(r",\s*([}\]])", r"\1", config))
    modern = "files" not in config
    if modern:
        assert COMPILER + "_namespaces/ts.ts" in entries
        order = []
    else:
        names = list(dict.fromkeys(s for s in config["files"] if s not in EXCLUDE))
        assert GEN in names
        graph = {COMPILER + p for p in names if p != GEN}
        assert graph <= entries.keys()
        entries = {p: oid for p, oid in entries.items() if not p.endswith(".ts") or p in LIBS or p in graph}
        order = ["/" + COMPILER + p[:-3] + ".js" for p in names]
    assert set(c["source_paths"]) <= entries.keys() and "src/lib/es5.d.ts" in entries
    return dict(sorted(entries.items())), modern, order


def diagnostics(messages, modern):
    table = {}
    for message, detail in messages.items():
        name = message.replace("*", "_Asterisk").replace("/", "_Slash").replace(":", "_Colon")
        name = re.sub(r"[^a-zA-Z0-9]+", "_", name)
        name = re.sub(r"^_([^0-9])", r"\1", name).rstrip("_")
        assert name not in table and re.fullmatch(r"[a-zA-Z_]\w*", name)
        entry = {k:v for k,v in detail.items() if not k.startswith("_")}
        entry["category"] = {"Warning":0, "Error":1, "Suggestion":2, "Message":3}[detail["category"]]
        entry.update(message=message, key=name[:100] + "_" + str(detail["code"]))
        table[name] = entry
    assignment = "export const Diagnostics = " + encode(table).decode().rstrip() + ";\n"
    return assignment if modern else "namespace ts {\n" + assignment + "}\n"


def mutate(fixed, rule):
    name = rule["path"]
    raw = fixed[name]
    eol = b"\r\n" if b"\r\n" in raw else b"\n"
    def pattern(value):
        return value.replace("\n", eol.decode()).encode()
    old = pattern(rule["old"])
    assert raw.count(old) == rule["count"]
    return {**fixed, name:raw.replace(old, pattern(rule["new"]))}


def extract_snapshot(c, fixture):
    base = BASELINES + PurePosixPath(fixture).stem + "."
    refs = {p:v["oid"] for p,v in c["outputs"].items() if p in {
        base+"types", base+"errors.txt", base+"symbols"
    }}
    assert refs
    text = materialize(refs)
    report = {}
    for p, raw in text.items():
        snapshot = raw.decode("utf-8-sig")
        assert not TOPIC.search(snapshot)
        if p.endswith("errors.txt"):
            points = [[int(code), int(line), int(col)] for line, col, code in
                      re.findall(r"(?m)^[^\r\n(]+\((\d+),(\d+)\): error TS(\d+):", snapshot)]
            report["errors"] = points
        report[p] = dict(oid=refs[p], sha256=sha(raw))
    return report


def create(c, rank, title):
    key = public_key(c)
    entries, modern, order = compiler_view(c)
    source = materialize(entries)
    prehash = {p:sha(raw) for p,raw in source.items()}
    assert prehash["LICENSE.txt"] == BOOT["sha256"]["LICENSE.txt"]
    assert all(entries[p] == c["inputs"][p]["oid"] for p in c["source_paths"])
    variant_refs = {p:c["outputs"][p]["oid"] for p in c["source_paths"]}
    ref = materialize(variant_refs)
    paths = fixtures(c)
    assert len(paths) == 1
    fixture = paths[0]
    oid = c["outputs"][fixture]["oid"]
    request = batch([oid], True)[oid]
    assert not TOPIC.search(request.decode("utf-8-sig")) and not TOPIC.search(title)
    rule, probes = plan(rank, request.decode("utf-8-sig"))
    assert not TOPIC.search(str(probes))
    wrong = mutate(ref, rule)
    assert ref != wrong and any(wrong[p] != source[p] for p in ref)
    assert set(probes) == {"pair", "variant", "control"}
    snapshot = extract_snapshot(c, fixture)
    version = ".".join(json.loads(source["package.json"])["version"].split(".")[:2])
    generated = diagnostics(json.loads(source[DIAG]), modern)
    snapshot_id = sha(encode(dict(pre=c["pre_rev"], tree=c["pre_tree"], files=prehash,
                                  generated=sha(generated.encode()), loader=BOOT["sha256"])))
    tests = dict(mutation=rule, probes=probes, pair_input=dict(path=fixture, oid=oid, sha256=sha(request)),
                 baseline=snapshot, historical_fix=variant_refs, order=order, version=version, modern=modern)
    for name, alt in [("reference",ref),("wrong",wrong)]:
        tests[name] = {p:sha(v) for p,v in alt.items()}
    text = (title + "\n").encode()
    assert sha(title.encode()) == c["requirement_title_sha256"]
    environment = dict(image="node:24.24.0-bookworm-slim", bootstrap=BOOT["sha256"]["typescript.js"],
                       evaluator=sha((HERE/"diagnose.cjs").read_bytes()),
                       preparation=sha((HERE/"assemble.py").read_bytes()))
    meta = dict(key=key, rank=rank, origin_url=c["origin_url"], pre_rev=c["pre_rev"], next_rev=c["next_rev"],
                pre_tree=c["pre_tree"], license=c["license"], allowed=c["source_paths"],
                visible=prehash, objects=entries, task=sha(text), snapshot=snapshot_id,
                judge=sha(encode(tests)+encode(environment)), environment=environment,
                issue=c["evidence"]["url"], event=c["evidence"]["event_source"],
                opened_title=c["requirement_title_sha256"], status="technical_only", caveat=CAVEATS.get(rank))
    case = PRIVATE / "cases" / key
    save(case/"meta.json", encode(meta))
    save(case/"task.txt", text)
    save(case/"hidden.json", encode(tests))
    # One portable visible prefix. Other cases restore the same projection from pinned blob IDs.
    if rank == 9:
        for path, content in source.items():
            save(case/"visible"/path, content)
    return dict(key=key, rank=rank, meta=sha(encode(meta)), task=meta["task"], judge=meta["judge"],
                snapshot=snapshot_id, files=len(entries), modern=modern, version=version,
                signal=c["test_signal"], caveat=meta["caveat"],
                status="prepared")


def packet(entry, smoke=False):
    case = PRIVATE / "cases" / entry["key"]
    meta = read(case / "meta.json")
    tests = read(case / "hidden.json")
    assert sha(encode(meta)) == entry["meta"] and meta["task"] == sha((case/"task.txt").read_bytes())
    assert meta["judge"] == sha(encode(tests)+encode(meta["environment"]))
    assert all(p.startswith(COMPILER) for p in meta["allowed"])
    assert set(tests["historical_fix"]) == set(meta["allowed"])
    source = materialize(meta["objects"])
    assert {p:sha(v) for p,v in source.items()} == meta["visible"]
    if (case/"visible").exists():
        assert all((case/"visible"/p).read_bytes() == v for p,v in source.items())
    checker = {"/"+p:v.decode("utf-8-sig") for p,v in source.items() if p.startswith(COMPILER) and p.endswith(".ts")}
    modern = tests["modern"]
    checker["/" + COMPILER + GEN] = diagnostics(json.loads(source[DIAG]), modern)
    libs = {"/lib."+PurePosixPath(p).name:v.decode("utf-8-sig") for p,v in source.items() if p in LIBS}
    bootstrap = (PRIVATE/"bootstrap/typescript.js").read_bytes()
    assert sha(bootstrap) == BOOT["sha256"]["typescript.js"]
    if smoke:
        probes = {"valid": dict(files={"demo.ts":"const value: number = 1;"}, phase="semantic",
                                types={"value":"number"}, syntax={}, identifiers={}, spans=[], options={}),
                  "mismatch": dict(files={"demo.ts":"const value: number = 'example';"}, phase="semantic",
                                   types={}, syntax={}, identifiers={}, spans=[], options={})}
        alternatives = dict(parent={})
        repeats = 1
    else:
        probes = tests["probes"]
        fixed = materialize(tests["historical_fix"])
        wrong = mutate(fixed, tests["mutation"])
        alternatives = {"parent":{}}
        for name, alt in (("reference", fixed),("wrong", wrong)):
            assert tests[name] == {p:sha(v) for p,v in alt.items()}
            alternatives[name] = {"/"+p:v.decode("utf-8-sig") for p,v in alt.items()}
        repeats = 3
    return dict(bootstrap=bootstrap.decode("utf-8-sig"), checker=checker, alternatives=alternatives,
                order=tests["order"], modern=modern, version=tests["version"], tests=probes,
                libs=libs, repeats=repeats)


def main():
    registered()
    rows = lines("earlier_than_pr")[::-1]
    requirements = {r["id"]:r["title"] for r in lines("requirements")}
    output = []
    selected = []
    for r in lines("screen", HERE):
        k = r["rank"]
        if not k or r["gate"] != "review_lead" or k > LIMIT:
            continue
        c = rows[k-1]
        assert r["key"] == public_key(c)
        if k in HOLD:
            output.append(dict(rank=k, key=r["key"], status=HOLD[k]))
            continue
        description = create(c,k,requirements[c["id"]])
        print(k,description["version"],description["files"],flush=True)
        selected.append(c)
        output.append(description)
    series(PRIVATE/"prepared-transitions.jsonl", bridge(selected[::-1], lines("history")))
    series(HERE/"selection.jsonl", output)


if __name__ == "__main__":
    main()
