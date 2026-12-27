"""Отдельная сверка эталона: JSONL или повтор по локальным Git-объектам. Без сети."""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

LAB = Path(__file__).resolve().parents[2]
BASE = "c853099725d0c320210fe4efa4dac33869977eb6"
SCRATCH = Path(tempfile.gettempdir()) / "cn3-field-20261227" / "reference-review"
FAMILIES = {"humanize": "donor", "pluralize": "calibration", "slugify": "heldout",
            "TinyColor": "heldout", "python-markdown2": "heldout"}
MODULES = {
    "humanize": {"src/humanize/i18n.py", "src/humanize/number.py", "src/humanize/filesize.py"},
    "python-markdown2": {"lib/markdown2.py"}, "pluralize": {"pluralize.js"},
    "slugify": {"slugify.js"}, "TinyColor": {"tinycolor.js"},
}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def same(actual, expected, check):
    # Не печатаем ни входов, ни ключей при расхождении. В частности, false != 0.
    if canonical(actual) != canonical(expected):
        raise ValueError(check)


def git(repo, *args, stdin=b""):
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", repo, *args], input=stdin,
        check=True, capture_output=True, timeout=60, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
    ).stdout


def blobs(repo, requests):
    source = io.BytesIO(git(repo, "cat-file", "--batch", stdin="".join(
        f"{rev}:{path}\n" for rev, path in requests).encode()))
    for rev, path in requests:
        _, kind, size = source.readline().split()
        content = source.read(int(size))
        if kind != b"blob" or source.read(1) != b"\n":
            raise ValueError("Git blob")
        yield rev, path, content


def load_product(repo, scratch):
    paths = git(repo, "ls-tree", "-r", "--name-only", BASE, "--", "continuum_next").decode().splitlines()
    for _, name, content in blobs(repo, [(BASE, name) for name in paths if name.endswith(".py")]):
        dest = scratch / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    sys.path.insert(0, str(scratch))
    import continuum_next

    same(Path(continuum_next.__file__).is_relative_to(scratch), True, "Store origin")
    same(continuum_next.__version__, "2.7.4", "Store version")
    return continuum_next.Store


def materialize(meta, sources, scratch):
    family = meta["family"]
    repo = sources / "repos" / family
    tip = meta["head_at_screen"]
    same(git(repo, "rev-list", "--max-parents=0", tip).decode().splitlines(), meta["roots"], "roots")
    parents = {rev: previous for rev, *previous in (
        row.split() for row in git(repo, "rev-list", "--parents", tip).decode().splitlines())}
    for item in meta["events"]:
        old, new = item["old_sha"], item["new_sha"]
        same(parents[new], [old], "not a single direct parent")
        changed = [path for path in MODULES[family] if meta["files"][old][path] != meta["files"][new][path]]
        same(sorted(changed), sorted(item["changed"]), "changed module")
        same(bool(changed), True, "empty transition")
    requests = []
    for rev, files in meta["files"].items():
        same(sorted(files), sorted(MODULES[family] | {meta["license_file"]}), "manifest paths")
        requests.extend((rev, path) for path in files)
    for rev, path, content in blobs(repo, requests):
        same(sha256(content).hexdigest(), meta["files"][rev][path], "source digest")
        if content != (sources / "snapshots" / family / rev / path).read_bytes():
            raise ValueError("adapter snapshot differs from Git")
        if path in MODULES[family]:
            dest = scratch / family / rev / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)


PYTHON = """
import json, sys
from pathlib import Path
if Path("lib/markdown2.py").exists():
    sys.path.insert(0, "lib")
    from markdown2 import markdown
    methods = {"markdown": markdown}
else:
    sys.path.insert(0, "src")
    from humanize import number, filesize
    methods = {name: getattr(number, name) for name in ("metric", "intword", "fractional", "scientific")}
    methods["naturalsize"] = filesize.naturalsize
print(json.dumps([methods[x["call"]](*x["args"], **x["kwargs"]) for x in json.load(sys.stdin)]))
"""

NODE = """
const fs = require('node:fs');
const [file] = fs.readdirSync('.');
const api = require('./' + file);
const fns = {
  singular: api.singular, plural: api.plural, slugify: api,
  rgb: (...a) => api(...a).toRgbString(),
  hex: (...a) => api(...a).toHexString(),
  mix: (...a) => api.mix(...a).toRgbString(),
  spin: (color, degrees) => api(color).spin(degrees).toRgbString()
};
const result = JSON.parse(fs.readFileSync(0, 'utf8')).map(({call, args, kwargs}) => {
  if (Object.keys(kwargs).length || (call === 'spin' && args.length !== 2)) throw Error('arguments');
  return fns[call](...args);
});
process.stdout.write(JSON.stringify(result));
"""


def execute(record, rev, scratch):
    family = record["family"]
    command = (["node", "-e", NODE] if family in {"pluralize", "slugify", "TinyColor"} else
               [sys.executable, "-I", "-B", "-S", "-X", "utf8", "-c", PYTHON])
    # Иной порядок четырёх проб, другая загрузка модуля; процесс не разделяется даже на общем SHA.
    response = subprocess.run(
        command, cwd=scratch / family / rev, input=canonical(record["inputs"][::-1]).encode(),
        capture_output=True, timeout=30, check=True,
        env={k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ},
    )
    return json.loads(response.stdout)[::-1]


def replay_store(store, raw, scratch):
    with tempfile.TemporaryDirectory(dir=scratch) as name:
        base = Path(name)
        for channel, content in raw["files"].items():
            (base / channel).write_bytes(canonical(content).encode())
        manifest = base / "watch.json"
        manifest.write_bytes(canonical({"workspace": "lab", "sources": raw["watch"]}).encode())
        # Имя автора — часть сериализованного подтверждения, поэтому берём значение стенда.
        db = store(base / "check.db", actor="oracle", strict=True, watch=manifest)
        task = db.create_task("Replay", "Verify", "Run", version=raw["initial"])["id"]
        db.claim_task(task, expected_revision=1)
        db.checkpoint_task(task, "Read", "Replay", entries=raw["entries"], expected_revision=2)
        actual = {s["source"]: s["observed"]["sha256"] for s in db.watch.observe() if s["state"] == "measured"}
        same(actual, {s["source"]: digest(raw["files"][s["source"]]) for s in raw["watch"]}, "watch")
        selected = db.select(task, ["other", "goal"], **raw["scope"])
        same(any(x["id"] == "goal" for x in selected["included"]), raw["included"], "select")
        result = db.context(task_id=task, full_scan=True, for_use=True, **raw["scope"])
        goal, = (c for c in result["matches"][0]["claims"] if c["id"] == "goal")
        same(goal, raw["claim"], "Store.context(full_scan=True)")


def projections(values):
    same(len(values), 4, "number of calls")
    same(all(isinstance(v, str) for v in values), True, "non-string result")
    payload = {"items": [{"slot": i, "value": v} for i, v in enumerate(values)]}
    clients = {f"cell{i}": value for i, value in enumerate(values)}
    clients.update(heading=values[0].strip().upper(), length=len(values[0]), linked=values[:2],
                   route=values[3 - len(values[1]) % 2], walk=values, alias=values[-1],
                   copy=json.loads(canonical(payload))["items"][0]["value"], wire=canonical(payload))
    return payload, clients


def verify_b(record, executions, key, scratch):
    results, outputs = {}, {}
    for side, field in (("after", "new_sha"), ("before", "old_sha")):
        if scratch:
            values = execute(record, record[field], scratch)
        else:
            values = [r["value"] for r in executions["primary", side]["value"]["items"]]
        results[side] = values
        observed, outputs[side] = projections(values)
        same(key[side], observed, "B source")
        for purpose in (["primary", "replica", "public_probe"] if side == "after" else ["primary", "replica"]):
            receipt = executions.pop((purpose, side))
            same(receipt["status"], "ok", "execution")
            same(receipt["record_sha256"], digest(record), "input binding")
            same(receipt["sha256"], digest(observed), "observation hash")
            same(receipt["value"], observed, "observation")
            if purpose != "public_probe":
                same(receipt["clients"], outputs[side], "B raw")
    same(len(executions), 0, "extra execution")
    before, after = outputs["before"], outputs["after"]
    clients = {k: {"before": v, "after": after[k], "changed": canonical(v) != canonical(after[k])}
               for k, v in before.items()}
    same(key["clients"], clients, "B key")
    return results, [k for k in clients if clients[k]["changed"]]


def verdict(ok):
    return "use" if ok else "recheck"


def verify_a(record, values, card, key, check, rows, store, scratch):
    case = card["id"]
    first, second = [rows.pop((case, rep)) for rep in (1, 2)]
    header = {k: record[k] for k in ("family", "split", "role", "event")}
    if check is None:
        header.update({k: key[k] for k in ("square", "condition", "factor")})
    same(case, "u" + digest(["card", header])[:7], "A card ID")
    for row in (first, second):
        same({k: row[k] for k in header}, header, "A receipt identity")
    raw, spec = first["result"], first["spec"]
    same(second["result"], raw, "Store repeats")
    same(second["spec"], spec, "Store scenarios")
    slot, active, affected = spec["slot"], spec["source"], spec["affected"]
    mode, channels = spec["mode"], spec["pair"]
    call = record["inputs"][slot]
    old, new = values["before"][slot], values["after"][slot]
    same(raw["version"], "2.7.4", "Store version")
    same(raw["initial"], record["old_sha"], "old SHA")
    same(raw["scope"], dict(version=record["new_sha"], strict=True, conditions="lab"), "new SHA")
    if check:
        stem = digest(["source", record["event"]])
        same(channels, ["p" + stem[:2], "q" + stem[2:4]], "A channels")
        same(active, channels[int(stem[4], 16) % 2], "A channel")
    else:
        same([channels, active, affected, mode, slot],
             [["x", "y"], key["factor"], key["condition"], key["square"], 3], "donor cell")
    same(affected in channels, True, "unknown affected channel")
    same(raw["files"], {c: dict(channel=c, input=call) for c in channels}, "A measured inputs")
    watched = [c for c in channels if mode != "missing" or c != affected]
    same(raw["watch"], [dict(kind="file", conditions="lab", source=c, path=c) for c in watched], "watch list")
    labels = {c: "goal" if c == active else "other" for c in channels}
    entries = list(raw["entries"])
    for channel, claim_id in labels.items():
        claim = entries.pop(0)
        same(claim, dict(kind="claim", id=claim_id, text="Retain output " + canonical(old),
                         complete_basis=mode != "version"), "claim binding")
        same(entries.pop(0), dict(kind="evidence", id="e-" + channel, claim=claim_id, source=channel,
                                  text="Measured: " + canonical(old), sha256=digest(raw["files"][channel]),
                                  conditions="lab", stance="supports"), "measurement binding")
    if mode == "withdraw":
        same(entries, [dict(kind="withdraw", target="e-" + affected, reason="sample withdrawn")], "withdrawal")
    elif mode == "counter":
        same(entries, [dict(kind="evidence", id="counter", source="alternative", claim=labels[affected],
                            stance="contradicts", text="disputed", conditions="lab", version="record-2")], "conflict")
    else:
        same(entries, [], "unexpected evidence")
    if store:
        replay_store(store, raw, scratch)

    # Причина выводится из условий, а не из ответа Store или ключа.
    blocking = {"version": ("V", ["version_different", "no_matching_observation"]),
                "missing": ("F", ["basis_unconfirmed", "no_matching_observation"]),
                "withdraw": ("W", ["proposed"]), "counter": ("C", ["contested"])}
    cause, reasons = blocking[mode] if active == affected or mode == "version" else (None, [])
    usable, preserved = not reasons, canonical(old) == canonical(new)
    same(raw["claim"]["reasons"], reasons, "A reasons")
    same([raw["included"], raw["claim"]["usable"], raw["claim"]["id"]], [usable, usable, "goal"], "A status")
    same(raw["claim"]["action"], verdict(usable), "A Store")
    basis = ([cause] if cause else []) + ([] if preserved else ["D"])
    expected = dict(id=case, slot=slot, before=old, after=new, basis=basis or ["T"], store=verdict(usable),
                    client=verdict(preserved), disagreement=usable != preserved, action=verdict(usable and preserved))
    same({k: key[k] for k in expected}, expected, "A key")
    same(sorted(card), sorted(["basis", "id", "kind", "dependency", "change", "claim", "scope"]), "A fields")
    same(sorted(card["basis"]), sorted("TVFWCD"), "A labels")
    rules = {"rounding", "precision", "lexicon", "validation", "nesting"}
    same(card["kind"], "rule" if record["kind"] in rules else "format", "A kind")
    same(card["dependency"], "version" if mode == "version" else "file", "A dependency")
    same(card["change"], record["summary"], "A change")
    same(canonical(call) in card["claim"] and canonical(old) in card["claim"], True, "A card")
    same("/".join(channels) in card["scope"] and f" {active}." in card["scope"], True, "A scope")
    detail = {"missing": "Нет сверки одного из файлов", "counter": "Один отчёт оспорен",
              "withdraw": "Одно измерение отозвано", "version": "Оба файла сверены, отзыва и спора нет"}[mode]
    notice = detail if mode == "version" else f"{detail}: {affected}"
    public = detail + " (адрес в журнале)" if check and mode != "version" else notice
    same(card["scope"].endswith(public + "."), True, "A scope notice")
    if check:
        file_hash = digest(raw["files"][active])[:8]
        measured = file_hash if active in watched else "нет"
        same(check["id"], case, "A observation ID")
        same(check["observation"], f"{notice}. Файл {active}: сохранён {file_hash}, сверка {measured}. "
             f"Публичная проба: str, {len(canonical(new).encode())} байт JSON.", "A public observation")
    return expected, [slot, mode, active == affected]


def verify_c(record, values, packet, key):
    graph, target = packet["graph"], packet["target"]
    snapshot = digest([record["old_sha"], record["new_sha"], record["inputs"]])[:16]
    scope = "lab-" + digest(record["kind"])[:5]
    roots = [f"r{i}" for i in range(1, 9)]
    same([graph["snapshot"], graph["scope"], graph["roots"]], [snapshot, scope, roots], "C graph identity")
    same(target, roots[record["target_index"]], "C assignment")
    nodes = {n["id"]: n for n in graph["nodes"]}
    same(len(nodes), len(graph["nodes"]), "C duplicate")
    probes = ["p1", "p2", "p3", "p4"]
    same(sorted(nodes), sorted(["s", "m1", "m2"] + probes + roots), "C inventory")
    for node in nodes.values():
        same([node["version"], node["scope"], node["revoked"]], [snapshot, scope, False], "C stale node")
    same([nodes[k]["text"] for k in ("s", "m1", "m2")],
         [record["summary"], "Входы: " + digest(record["inputs"])[:16],
          "Источник: " + digest(record["new_sha"])[:16]], "C provenance")
    same([[nodes[k]["kind"], nodes[k]["requires"]] for k in ("s", "m1", "m2")],
         [["scope", []], ["manifest", ["s"]], ["manifest", ["s"]]], "C manifests")
    changed = set()
    for i, name in enumerate(probes):
        node = nodes[name]
        old, new = values["before"][i], values["after"][i]
        fields = ["kind", "requires", "text", "saved", "current"]
        same([node[k] for k in fields], ["probe", ["m1", "m2" if i % 2 else "s"],
             canonical(record["inputs"][i]), digest(old)[:16], digest(new)[:16]], "C probe provenance")
        same(node["saved"] == node["current"], old == new, "C truncated measurement")
        if old != new:
            changed.add(name)
    order = sorted(probes, key=lambda p: digest([snapshot, "group", p]))
    groups = [[p] for p in probes] + [order[i:i+2] for i in range(3)] + [order[:3]]
    for root, group in zip(roots, sorted(groups, key=lambda g: digest([snapshot, "choice", g])), strict=True):
        same([nodes[root][k] for k in ("kind", "requires", "text")],
             ["decision", group, "Перенести проверку " + ", ".join(group) + "?"], "C root dependencies")

    # Сверху вниз: повторно встретившийся предок входит в ответ один раз.
    def visit(name, ancestors):
        if name in ancestors:
            raise ValueError("C cycle")
        deps = nodes[name]["requires"]
        return {name}.union(*(visit(dep, ancestors | {name}) for dep in deps))

    closures = {r: visit(r, set()) for r in roots}
    closure = closures[target]
    action = "recheck" if changed & closure else "use"
    same([key["target"], sorted(key["closure"]), sorted(key["basis"]), key["action"]],
         [target, sorted(closure), sorted(closure - {target}), action], "C key")
    return {r: dict(closure=sorted(c), action="recheck" if c & changed else "use") for r, c in closures.items()}


def manifests(part):
    families = {name for name, role in FAMILIES.items() if (role == "heldout") == (part == "heldout")}
    records, metadata = {}, []
    for family in sorted(families):
        meta = json.loads((LAB / "corpus" / part / (family + ".json")).read_bytes())
        same([meta["family"], meta["split"], meta["role"]], [family, part, FAMILIES[family]], "split")
        same(len(meta["events"]), 8, "pair count")
        used = set()
        for item in meta["events"]:
            old, new = item["old_sha"], item["new_sha"]
            used.update((old, new))
            event = sha256(f"{old}:{new}".encode()).hexdigest()[:12]
            same([item["event"], event in records, old == new], [event, False, False], "event")
            same(item["target_index"], sha256(f"cn3:c:20261227:{event}".encode()).digest()[0] % 8, "target")
            records[event] = dict(family=family, split=part, role=meta["role"], **item)
        same(sorted(used), sorted(meta["files"]), "snapshot coverage")
        metadata.append(meta)
    return records, metadata


def read_tables(root, part, records):
    raw = root / "raw/oracle" / part
    corpus = root / "corpus/oracle" / part
    files = {path.stem: path for directory in (raw, corpus) for path in directory.glob("*.jsonl")}
    names = {"a_cards", "a_key", "a_checks", "b_key", "c_graphs", "c_key", "capture", "store", "executions"}
    if part == "dev":
        names.update({"a_contrast_cards", "a_contrast_key"})
    else:
        seal = (LAB / "registration/oracle_heldout.sha256").read_text(encoding="utf-8").splitlines()
        same(sorted(seal), sorted(f"{sha256(p.read_bytes()).hexdigest()}  {p.relative_to(root).as_posix()}"
                                  for p in files.values()), "heldout seal")
    same(sorted(files), sorted(names), "files")
    capture = json.loads(files.pop("capture").read_bytes())
    same(capture["log_sha256"], sha256(files["executions"].read_bytes()).hexdigest(), "execution log digest")
    same([capture["events"], capture["elapsed_ns"] > 0], [len(records), True], "series")
    tables = {ev: {"store": {}, "executions": {}, "a_contrast_cards": {}, "a_contrast_key": {}} for ev in records}
    for name, filename in files.items():
        for line in filename.read_bytes().splitlines():
            row = json.loads(line)
            event = row["event"]
            for field in ("family", "split", "role"):
                same(row[field], records[event][field], "row binding")
            table = tables[event]
            if name in ("executions", "store"):
                same(type(row["duration_ns"]) is int and row["duration_ns"] > 0, True, "duration")
                index = (row["purpose"], row["side"]) if name == "executions" else (row["id"], row["repeat"])
            elif name.startswith("a_contrast_"):
                same(row["role"], "donor", "contrast split")
                index = (row["square"], row["condition"], row["factor"])
            else:
                same(name in table, False, "duplicate key")
                table[name] = row
                continue
            same(index in table[name], False, "duplicate receipt")
            table[name][index] = row
    return tables


def review(args, scratch):
    store = load_product(args.store_root, scratch) if scratch else None
    evidence, frames, squares = {}, {}, []
    for part in ("dev", "heldout"):
        records, families = manifests(part)
        tables = read_tables(LAB if part == "dev" else args.heldout_root, part, records)
        for meta in families:
            if scratch:
                materialize(meta, args.sources, scratch)
            events = [entry["event"] for entry in meta["events"]]
            same(events, sorted(events), "numbering")
            order = sorted(events, key=lambda e: digest(["frame-27", e]))
            for number, ev in enumerate(events, 1):
                record, table = records[ev], tables[ev]
                same(ev in evidence, False, "cross-family event")
                values, clients = verify_b(record, table["executions"], table["b_key"], scratch)
                graph = verify_c(record, values, table["c_graphs"], table["c_key"])
                same(table["a_cards"]["number"], number, "A numbering")
                result, frame = verify_a(record, values, table["a_cards"]["card"], table["a_key"],
                                         table["a_checks"], table["store"], store, scratch)
                rank = order.index(ev)
                same(frame, frames.setdefault(rank, frame), "frame assignment across families")
                contrasts = {}
                for cell, row in table["a_contrast_cards"].items():
                    answer, _ = verify_a(record, values, row["card"], table["a_contrast_key"].pop(cell),
                                         None, table["store"], store, scratch)
                    contrasts[answer["id"]] = answer["action"]
                    squares.append(cell)
                same([len(table["a_contrast_key"]), len(table["store"])], [0, 0], "extra A receipt")
                evidence[ev] = dict(family=meta["family"], values_sha256=digest(values), A=result,
                                    B_changed=clients, C=graph, target=table["c_key"]["target"], donor=contrasts)
    same(sorted(squares), sorted((s, a, b) for s in ("withdraw", "missing") for a in "xy" for b in "xy"),
         "donor completeness")
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--heldout-root", type=Path, default=LAB)
    parser.add_argument("--store-root", type=Path, help="Git-корень с базой 2.7.4; включает живой повтор")
    parser.add_argument("--sources", type=Path, default=SCRATCH.parent / "sources")
    parser.add_argument("--evidence", type=Path, help="Новый файл с ключом; хранить отдельно до раскрытия")
    args = parser.parse_args()
    if args.store_root:
        SCRATCH.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SCRATCH) as path:
            evidence = review(args, Path(path))
    else:
        evidence = review(args, None)
    if args.evidence:
        with args.evidence.open("x", encoding="utf-8", newline="\n") as out:
            out.write(canonical(evidence) + "\n")
    mode = "live" if args.store_root else "records"
    print(f"reference {mode}: OK; evidence_sha256={digest(evidence)}")


if __name__ == "__main__":
    main()
