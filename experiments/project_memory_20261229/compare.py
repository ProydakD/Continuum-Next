"""Парное сравнение watch на Git-истории и сверенных исходниках внешнего пилота."""
import argparse
import ast
from collections import Counter
from hashlib import sha256
import inspect
import json
from pathlib import Path
import subprocess
import tempfile

from continuum_next import Store

BASE = "13c1f57c1359214d28ee750fffb8eede4e855be7"
CORPUS = Path(__file__).resolve().parents[1] / "continuum3_external/field-20261227/corpus"


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def local_pairs():
    log = git("log", "--first-parent", "--diff-filter=M", "--raw", "--no-abbrev", "--format=%H",
              "-n", "10", BASE, "--", "continuum_next/*.py")
    for line in log.decode().splitlines():
        if line.startswith(":"):
            meta, path = line.split("\t")
            old, new = meta.split()[2:4]
            yield commit, path, git("cat-file", "blob", old), git("cat-file", "blob", new)
        elif line:
            commit = line


def external_pairs(name):
    meta = json.loads((CORPUS / (name + ".json")).read_bytes())
    root = Path(tempfile.gettempdir()) / "cn3-field-20261227/sources/snapshots" / meta["family"]
    for event in meta["events"]:
        for path in event["changed"]:
            versions = []
            for side in ("old_sha", "new_sha"):
                revision = event[side]
                raw = (root / revision / path).read_bytes()
                if sha256(raw).hexdigest() != meta["files"][revision][path]:
                    raise ValueError(f"{name} {revision} {path}: SHA-256")
                versions.append(raw)
            yield event["new_sha"], path, *versions


def reference(raw):
    """Имена по объявлениям, конец блока независимо находит стандартный inspect."""
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.splitlines(keepends=True)
    module = ast.parse(text)
    result = {}

    def add(body, prefix):
        counts = Counter(node.name for node in body if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
        for node in body:
            if isinstance(node, ast.ClassDef) and not prefix and counts[node.name] == 1:
                add(node.body, node.name + ".")
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or counts[node.name] != 1:
                continue
            start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            if node.decorator_list and not lines[start - 1].lstrip().startswith("@"):
                raise ValueError(f"Check decorator manually: {node.name}")
            result[prefix + node.name] = "".join(inspect.getblock(lines[start - 1:])).rstrip("\n")

    add(module.body, "")
    return result


def read_after(root, kind, before, after, symbols):
    path = root / "subject.py"
    path.write_bytes(before)
    spec = dict(kind=kind, path=path.name, conditions="local", source="module")
    sources = ([spec] if kind == "file" else
               [dict(spec, source=name, symbol=name) for name in symbols])
    profile = root / "watch.json"
    profile.write_bytes(json.dumps(dict(workspace="lab", sources=sources)).encode())
    store = Store(root / "test.sqlite3", watch=profile, actor="reader", strict=True)
    signals = {s["source"]: s for s in store.scan()["signals"]}
    task = store.create_task("Python", "Text", "Compare", version="before", complete_basis=True)["id"]
    store.claim_task(task, expected_revision=1)
    entries, ids = [], {}
    for i, name in enumerate(symbols):
        key = f"def{i}"
        ids[key] = name
        source = "module" if kind == "file" else name
        signal = signals[source]
        if signal["state"] != "measured":
            raise ValueError((name, signal))
        entries.extend([
            dict(kind="claim", id=key, text=f"Recorded definition of {name}"),
            dict(kind="evidence", id=f"sample{i}", claim=key, stance="supports", text="Definition text",
                 source=source, conditions="local", **signal["observed"]),
        ])
    store.finish_task(task, "Recorded", entries=entries, conclusions=list(ids), expected_revision=2)
    path.write_bytes(after)
    result = store.context(task_id=task, version="after", conditions="local", for_use=True, max_bytes=65536)
    card, = result["matches"]
    if card["truncated"] or len(card["claims"]) != len(ids):
        raise AssertionError("incomplete card")
    if any(c["action"] not in ("use", "recheck") for c in card["claims"]):
        raise AssertionError("unexpected action in paired comparison")
    return {ids[c["id"]] for c in card["claims"] if c["action"] == "use"}


def compare(pairs, kind):
    counts = Counter()
    commits = set()
    seen, uses = Counter(), Counter()
    edited = set()
    for commit, path, before, after in pairs:
        if before == after:
            raise ValueError(f"{commit} {path}: identical modules")
        commits.add(commit)
        counts["files"] += 1
        old, new = reference(before), reference(after)
        edited.update((path, name) for name in old.keys() & new.keys() if old[name] != new[name])
        names = sorted(old)
        for start in range(0, len(names), 16):
            group = names[start:start + 16]
            expected = {name for name in group if old[name] == new.get(name)}
            with tempfile.TemporaryDirectory() as work:
                used = read_after(Path(work), kind, before, after, group)
            seen.update((path, name) for name in group)
            uses.update((path, name) for name in used)
            counts.update(definitions=len(group), unchanged=len(expected), use=len(used),
                          false_use=len(used - expected), unnecessary_recheck=len(expected - used))
            if used - expected or (kind != "file" and expected - used):
                print("Check:", commit[:10], path, "false use", sorted(used - expected),
                      "unnecessary recheck", sorted(expected - used))
    counts["commits"] = len(commits)
    # Дополнительное сравнение только на адресах, где хотя бы однажды изменилось тело.
    counts["edited_addresses"] = len(edited)
    counts["edited_samples"] = sum(seen[key] for key in edited)
    counts["edited_use"] = sum(uses[key] for key in edited)
    if counts["false_use"] or (kind != "file" and counts["use"] * 4 < counts["definitions"]):
        raise AssertionError(counts)
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="только file, работает на 2.8.0")
    parser.add_argument("--external", action="store_true", help="также прочесть локальный кеш field-20261227")
    args = parser.parse_args()
    mode = "file" if args.baseline else "python_definition"
    print("Continuum Next", mode, compare(local_pairs(), mode), flush=True)
    if args.external:
        for family in ("dev/humanize", "heldout/python-markdown2"):
            print(family, mode, compare(external_pairs(family), mode), flush=True)
