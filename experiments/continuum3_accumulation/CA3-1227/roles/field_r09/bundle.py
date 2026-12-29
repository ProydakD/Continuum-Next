"""Воспроизводимые закрытые карточки и обезличенная квитанция до исполнения."""
from datetime import datetime, timezone
import io
from pathlib import Path
import re
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from field import (HERE, OUT, check_inputs, encode, git, objects, put, read, rows, save, sha, source, strict)

CASES = OUT / "cases"
SELECTION = ((1, "package"), (6, "package"), (8, "package"), (155, "module"))
IMAGE = "python:3.13-slim-bookworm"
LIMITS = ["--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
          "--security-opt=no-new-privileges", "--pids-limit=128", "--user=65534:65534",
          "--cpus=1", "--memory=1536m", "--memory-swap=1536m",
          "--tmpfs=/tool:rw,exec,nosuid,nodev,size=640m,mode=1777",
          "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777", "-i", "--rm"]


def listing(card, stage):
    tree = git("ls-tree", "-r", "-z", "--full-tree", card["pre_rev" if stage == "pre" else "next_rev"])
    assert sha(tree) == card[stage + "_manifest"]["manifest_sha256"]
    selected = {}
    for entry in tree.split(b"\0")[:-1]:
        fields, path = entry.decode().split("\t", 1)
        if not path.startswith("pandas/") or not path.endswith(".py"):
            continue
        if path.startswith("pandas/tests/") or Path(path).name in ("conftest.py", "setup.py"):
            continue
        mode, kind, oid = fields.split()
        assert mode == "100644" and kind == "blob"
        assert re.fullmatch(r"pandas/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py", path)
        selected[path] = oid
    return selected


def make_case(c, rank, mode, condition, evidence, title, tree, blobs, data):
    ident = f"c{rank:03}"
    folder = CASES / ident
    (target,) = c["source_paths"]
    pre, post = tree
    assert set(pre) == set(post)
    assert [p for p in pre if pre[p] != post[p]] == [target]
    assert pre[target] == c["inputs"][target]["oid"] and post[target] == c["outputs"][target]["oid"]
    before = blobs[pre[target]]
    after = blobs[post[target]]
    material = pre if mode == "package" else {target: pre[target]}
    visible = {}
    for path, oid in material.items():
        body = blobs[oid]
        visible[path] = sha(body)
        data[sha(body)] = body
    save(folder / "visible/manifest.json", {p: dict(oid=material[p], sha256=v) for p, v in visible.items()})
    save(folder / "reference.json", dict(path=target, oid=post[target], sha256=sha(after)))
    # Заголовок хранится байт-в-байт; не добавляем перевод строки к событию.
    task = title.encode()
    assert sha(task) == c["requirement_title_sha256"]
    put(folder / "task.txt", task)
    variants = {"before": sha(before), "reference": sha(after)}
    data[sha(after)] = after
    for name, pair in read(CASES / "mutations.json")[ident].items():
        old, new = (v.encode() for v in pair)
        assert after.count(old) == 1
        candidate = after.replace(old, new)
        variants[name] = sha(candidate)
        data[sha(candidate)] = candidate
    assert len(set(variants.values())) == len(variants)
    assert set(variants) == {"before", "reference", "wrong"} | ({"alternative"} if mode == "module" else set())
    judge = (folder / "judge.py").read_bytes()
    data[sha(judge)] = judge
    package = dict(case=ident, mode=mode, target=target, visible=visible, variants=variants, judge=sha(judge))
    criteria = dict(mode=mode, test=sha(judge), child=condition["child"], runner=condition["runner"])
    meta = dict(id=ident, status="diagnostic_not_issued",
                scope="public_api" if mode == "package" else "authored_partial_factory_contract_only",
                origin_url=c["origin_url"], pre_rev=c["pre_rev"], next_rev=c["next_rev"],
                pre_tree=c["pre_tree"], next_tree=c["next_tree"], license=c["license"],
                license_sha256=c["license_files"]["LICENSE"]["sha256"], allowed=c["source_paths"],
                event_source=c["evidence"]["event_source"], evidence=evidence,
                early_requirement="title_only_pr_commits_not_in_frozen_git", visible=visible, task=sha(task),
                snapshot=sha(encode(dict(visible=visible, environment=condition, pre_rev=c["pre_rev"]))),
                judge=sha(encode(criteria)), criteria=criteria, environment=condition,
                variants=variants, invocation="py -3.12 -IBS -X utf8 roles/field_r09/dispatch.py --run")
    save(folder / "meta.json", meta)
    return package


def build():
    check_inputs()
    individual = list(rows(OUT / "native-evidence.jsonl"))
    assert all(r["states"]["pre"]["required"] and r["states"]["ref"]["required"] for r in individual)
    archives = read(HERE / "dependencies.json")
    controller = (HERE / "child.py").read_bytes()
    condition = dict(bootstrap=IMAGE, limits=LIMITS, interpreter="CPython 3.12.0 Linux x86_64",
                     child=sha(controller), runner=sha((HERE / "isolate.py").read_bytes()),
                     archives=sha(encode(archives)))
    cards = strict()
    evidence = {r["id"]: r for r in rows(OUT / "event-check.jsonl")}
    titles = {r["id"]: r["title"] for r in source("requirements")}
    pairs = [(cards[r - 1], r, m) for r, m in SELECTION]
    trees = {rank: (listing(c, "pre"), listing(c, "fix")) for c, rank, _ in pairs}
    content = dict(objects(oid for c, rank, mode in pairs for tree in trees[rank]
                           for p, oid in tree.items() if mode == "package" or p in c["source_paths"]))
    data = {sha(controller): controller}
    selected = [make_case(c, rank, mode, condition, evidence[c["id"]], titles[c["id"]],
                          trees[rank], content, data) for c, rank, mode in pairs]
    plan = dict(archives=archives, child=sha(controller), cases=selected)
    save(OUT / "execution-plan.json", plan)
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, mode="w") as archive:
        def add(name, body, compressed=True):
            zinfo = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            zinfo.create_system = 3
            zinfo.external_attr = 0o600 << 16
            archive.writestr(zinfo, body, compress_type=zipfile.ZIP_DEFLATED if compressed else zipfile.ZIP_STORED)
        add("plan.json", encode(plan))
        for digest, blob in sorted(data.items()):
            assert digest == sha(blob)
            add("objects/" + digest, blob)
        for record in archives:
            body = (OUT / "archives" / record["name"]).read_bytes()
            assert sha(body) == record["sha256"]
            add("archives/" + record["name"], body, False)
    raw = payload.getvalue()
    assert len(raw) < 170_000_000
    return raw, plan


def freeze():
    raw, plan = build()
    public = ("registration.md", "inputs.json", "selection.md", "field.py", "history.py", "native.py",
              "history.json", "native.json", "native-dispositions.jsonl", "fetch.py", "dependencies.json",
              "child.py", "isolate.py", "bundle.py", "dispatch.py", "verify.py")
    hashes = {p: sha((HERE / p).read_bytes()) for p in public}
    private = {p.relative_to(OUT).as_posix(): sha(p.read_bytes()) for p in sorted(CASES.rglob("*")) if p.is_file()}
    frozen = HERE / "frozen.json"
    timestamp = read(frozen)["utc"] if frozen.exists() else datetime.now(timezone.utc).isoformat()
    receipt = dict(utc=timestamp, files=hashes, private=private, image_name=IMAGE, limits=LIMITS,
                   payload=sha(raw), bytes=len(raw), plan=sha((OUT / "execution-plan.json").read_bytes()),
                   cases=[dict(label=c["case"], mode=c["mode"], files=len(c["visible"]),
                               variants=list(c["variants"]), repeats=3) for c in plan["cases"]])
    save(frozen, receipt)
    print("payload", len(raw), receipt["payload"], "frozen", sha(frozen.read_bytes()))
    return raw, receipt


if __name__ == "__main__":
    freeze()
