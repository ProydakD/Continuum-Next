"""Статическая необходимость собственного расширения. Проект не импортируется."""
import ast
from collections import Counter
import re
import sys
from pathlib import Path
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
from field import HERE, OUT, check_inputs, encode, git, ledger, objects, read, rows, save, sha, source, strict

ROOT = "pandas/__init__.py"
API = "pandas/core/api.py"
ALGORITHMS = "pandas/core/algorithms.py"
MODULES = ("pandas._libs.missing", "pandas._libs.tslib", "pandas.hashtable")
BOOT = (ROOT, API, ALGORITHMS, "setup.py", "LICENSE")


def read_trees(roots):
    """Пересчитать полный ls-tree каждой точки по реальным деревьям, а не дельтам списка."""
    cache = {}
    pending = set(roots)
    while pending:
        added = set()
        for oid, body in objects(sorted(pending), "tree", chunk=1024):
            items = []
            offset = 0
            while offset < len(body):
                end = body.index(b"\0", offset)
                mode, name = body[offset:end].split(b" ", 1)
                child = body[end + 1:end + 21].hex()
                assert len(child) == 40 and b"/" not in name
                if mode == b"40000":
                    added.add(child)
                items.append((mode, name, child))
                offset = end + 21
            assert offset == len(body)
            cache[oid] = items
        pending = added.difference(cache)
    return cache


def entries(cache, oid, parent=b""):
    for mode, name, child in cache[oid]:
        path = parent + name
        if mode == b"40000":
            yield from entries(cache, child, path + b"/")
        else:
            assert mode in (b"100644", b"100755", b"120000", b"160000")
            yield path, mode, child


def manifests(cards):
    targets = {c[rev]: (c[tree], c[meta]) for c in cards
               for rev, tree, meta in (("pre_rev", "pre_tree", "pre_manifest"),
                                       ("next_rev", "next_tree", "fix_manifest"))}
    required = {rev: {} for rev in targets}
    for c in cards:
        for side, field in (("pre_rev", "inputs"), ("next_rev", "outputs")):
            rev = c[side]
            for p, obj in c[field].items():
                assert required[rev].setdefault(p, obj["oid"]) == obj["oid"]
    trees = read_trees(x[0] for x in targets.values())
    print("tree objects:", len(trees), flush=True)
    by_rev = {}
    for rev, (oid, expected) in targets.items():
        listing = bytearray()
        items = {}
        links = []
        binaries = []
        for raw, mode, child in entries(trees, oid):
            typ = b"commit" if mode == b"160000" else b"blob"
            listing.extend(mode + b" " + typ + b" " + child.encode() + b"\t" + raw + b"\0")
            path = raw.decode("utf8")
            if mode in (b"120000", b"160000"):
                links.append(path)
            if path.startswith("pandas/") and path.lower().endswith((".so", ".pyd", ".pyc", ".pyo", ".dylib", ".dll")):
                binaries.append(path)
            if path in BOOT or path.startswith("pandas/"):
                items[path] = child
        assert expected["rev"] == rev and sha(listing) == expected["manifest_sha256"]
        assert expected["links"] + expected["submodules"] == len(links)
        assert not any(p.startswith("pandas/") for p in links)
        assert not binaries
        assert all(items[p] == obj for p, obj in required[rev].items())
        module_paths = {}
        for module in MODULES:
            base = module.replace(".", "/")
            module_paths[module] = sorted(
                p for p in items if p.startswith((base + ".", base + "/")))
        by_rev[rev] = dict(bootstrap={p: items[p] for p in BOOT}, paths=module_paths,
                           links=len(links), compiled=len(binaries), manifest=sha(listing))
    for c in cards:
        for side, field in (("pre_rev", "inputs"), ("next_rev", "outputs")):
            rev = c[side]
            root = by_rev[rev]["bootstrap"]
            assert root["LICENSE"] == c["license_files"]["LICENSE"]["oid"]
            assert root["setup.py"] == c["build_manifests"]["setup.py"]["oid"]
    return by_rev


def imports(blob):
    # Формы валидны в CPython. Импорты под условиями, try и в функциях не являются доказательством.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(blob)
    except SyntaxError:
        return None
    direct = {}
    for item in tree.body:
        if isinstance(item, ast.ImportFrom):
            if item.level:
                direct.setdefault("relative", item.lineno)
            elif item.module:
                direct.setdefault(item.module, item.lineno)
        elif isinstance(item, ast.Import):
            for entry in item.names:
                direct.setdefault(entry.name, item.lineno)
    return direct


def setup_line(blob, module):
    suffix = module.removeprefix("pandas.")
    path = suffix.replace(".", "/")
    key = r"['\"]" + re.escape(suffix) + r"['\"]\s*:" if "." in suffix else suffix + r"\s*="
    pattern = key + r"\s*\{\s*['\"]pyxfile['\"]\s*:\s*['\"]" + re.escape(path) + r"['\"]"
    text = blob.decode()
    match = re.search(pattern, text)
    if not match:
        return None
    return text.count("\n", 0, match.start()) + 1


def resolve(by_rev):
    meta = {}
    for path in (ROOT, API, "setup.py"):
        for oid, body in objects(r["bootstrap"][path] for r in by_rev.values()):
            if path == "setup.py":
                meta[oid] = {m: setup_line(body, m) for m in MODULES}
            else:
                meta[oid] = imports(body)
    needed = {r["bootstrap"][ALGORITHMS] for r in by_rev.values()
              if MODULES[0] not in meta[r["bootstrap"][API]]}
    for oid, body in objects(sorted(needed)):
        meta[oid] = imports(body)
    for r in by_rev.values():
        core = r["bootstrap"]
        chain = []
        def require(path, target):
            direct = meta[core[path]]
            assert direct and target in direct, (path, target, core[path])
            chain.append([path, direct[target], target])
        require(ROOT, "pandas.core.api")
        if MODULES[0] in meta[core[API]]:
            module = MODULES[0]
            require(API, module)
        else:
            require(API, "pandas.core.algorithms")
            algorithms = meta[core[ALGORITHMS]]
            module = MODULES[1] if MODULES[1] in algorithms else MODULES[2]
            require(ALGORITHMS, module)
        build_line = meta[core["setup.py"]][module]
        candidates = r.pop("paths")[module]
        base = module.replace(".", "/")
        assert base + ".pyx" in candidates and build_line, (core["setup.py"], module, candidates)
        assert all(p in (base + ".pyx", base + ".pxd", base + ".pyi") for p in candidates), candidates
        r.update(required=module, candidates=candidates, imports=chain, setup_line=build_line)
    print("mandatory witnesses:", dict(Counter(x["required"] for x in by_rev.values())), flush=True)


def changed_imports(cards):
    source_ids = {d["oid"] for c in cards for side in ("inputs", "outputs")
                  for path, d in c[side].items() if path in c["source_paths"]}
    findings = {}
    for pos, (oid, body) in enumerate(objects(sorted(source_ids)), 1):
        tree = imports(body)
        if tree is None:
            findings[oid] = dict(status="unparsed")
            continue
        mandatory = [(n, name) for name, n in tree.items() if name == "pandas" or name.startswith("pandas.")]
        native = [(n, name) for n, name in mandatory if re.match(r"^pandas\.(?:_libs|tslib|lib|hashtable)\b", name)]
        if mandatory:
            findings[oid] = dict(status="needs_package", first=min(mandatory),
                                 direct_native=min(native) if native else None)
        elif "relative" in tree:
            findings[oid] = dict(status="relative_import", first=tree["relative"])
        else:
            findings[oid] = dict(status="inspect_autonomous")
        if pos % 400 == 0:
            print("production AST", pos, "/", len(source_ids), flush=True)
    return findings


def main():
    check_inputs()
    cards = strict()
    by_rev = manifests(cards)
    resolve(by_rev)
    findings = changed_imports(cards)
    hints = {r["id"]: r["manifest_or_existing_source_markers"] for r in source("runtime_limits")}
    faults = {r["id"]: r["status"] for r in rows(OUT / "extra-paths.jsonl")}
    details = []
    preview = []
    for rank, c in enumerate(cards, 1):
        states = {}
        changed = {}
        direct = {}
        for version, side, rev in (("pre", "inputs", "pre_rev"), ("ref", "outputs", "next_rev")):
            states[version] = by_rev[c[rev]]
            changed[version] = {p: dict(oid=b["oid"], **findings[b["oid"]])
                                for p, b in c[side].items() if p in c["source_paths"]}
            direct[version] = any(row.get("direct_native") for row in changed[version].values())
            assert states[version]["required"]
        potential = any(j["status"] != "needs_package" for changes in changed.values() for j in changes.values())
        details.append(dict(id=c["id"], newest_rank=rank, pre_rev=c["pre_rev"], next_rev=c["next_rev"],
                            states=states, changed=changed, markers=hints[c["id"]], additional=faults.get(c["id"])))
        preview.append(dict(rank=rank, inherited_status=c["status"], timing="prior_to_git_and_pr",
                            witness=[state["required"] for state in states.values()],
                            direct_native=[direct["pre"], direct["ref"]], inspect_autonomous=potential,
                            additional=faults.get(c["id"]), outcome="native_import_required"))
    ledger(OUT / "native-evidence.jsonl", details)
    ledger(HERE / "native-dispositions.jsonl", preview)
    info = dict(cases=len(cards), states=2 * len(cards), unique_revisions=len(by_rev),
                unique_witness=Counter(x["required"] for x in by_rev.values()),
                witness_pre=Counter(x["witness"][0] for x in preview),
                witness_post=Counter(x["witness"][1] for x in preview),
                compiled_in_package=sum(x["compiled"] > 0 for x in by_rev.values()),
                links_somewhere_outside_package=sum(x["links"] > 0 for x in by_rev.values()),
                prebuild_markers=Counter(k for c in cards for k in hints[c["id"]]),
                without_direct_native_pre=sum(not p["direct_native"][0] for p in preview),
                without_direct_native_post=sum(not p["direct_native"][1] for p in preview),
                changed_unique_blobs=Counter(v["status"] for v in findings.values()),
                autonomous_needs_review=[p["rank"] for p in preview if p["inspect_autonomous"]],
                blocked_both=len(preview), ordinary_import_candidates_remaining=0,
                evidence_sha256=sha((OUT / "native-evidence.jsonl").read_bytes()))
    save(HERE / "native.json", info)
    print(encode(info).decode())


if __name__ == "__main__":
    main()
