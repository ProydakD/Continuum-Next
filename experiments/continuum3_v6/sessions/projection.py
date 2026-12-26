"""Только IV/1. Текст наблюдения — данные, не исполняемый сценарий."""

import json
from pathlib import Path
import re
import subprocess

from ..transport import digest, encode, sha256


PERMISSIONS = dict(read="**/*", search="**/*", edit="**/*.js", test="visible", transfer=False)
CONTEXT = dict(scope="archive", version="measured", conditions="local")
TOOLS = ["search", "read", "edit", "test", "submit", "refuse"]
DEMO_FILES = {
    "lib/batches.js": "module.exports.canDispatch = count => count > 7;\n",
    "lib/racks.js": "module.exports.canStore = count => count > 5;\n",
}
DEMO_TASK = {
    "project": "demo", "case": "sample", "panel": "diagnostic", "split": "dev",
    "revision": digest(DEMO_FILES), "permissions": {**PERMISSIONS, "transfer": True},
    "requirement": "Dispatch batches at the minimum item count too. Keep storage rules unchanged.",
    "snapshot": digest({path: sha256(text.encode()) for path, text in DEMO_FILES.items()}),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def public_tree(index: Path, task: dict) -> dict:
    from ..js_judge.visible import read_tree, tree_hash

    name = task["case"]
    require(re.fullmatch(r"[a-zA-Z0-9_-]+", name), "invalid case")
    require(task["permissions"] == PERMISSIONS, "not an approved local IV/1 projection")
    require(task["split"] in ("dev", "check") and task["panel"] in ("primary", "guard"),
            "unexpected assignment")
    root = index.parent / name
    require(root.resolve().parent == index.parent.resolve() and not root.is_symlink(),
            "unexpected tree root")
    files = read_tree(root)
    require(files and tree_hash(files) == task["snapshot"], "snapshot changed")
    return {path: raw.decode("utf-8") for path, raw in files.items()}


def event(obs: dict, session: int) -> dict:
    require(obs["session"] == session and sha256(obs["text"].encode()) == obs["sha256"],
            "unverified observation")
    require(re.fullmatch(r"[0-9a-f]{40,64}", obs["revision"]), "invalid source revision")
    payload = {k: obs[k] for k in ("revision", "text", "at", "probe", "stdout")}
    require(len(encode(payload)) <= 1024, "oversized Journal/1 observation")
    return dict(op="put", id=f"s{session}", key=f"observation{session}", **CONTEXT,
                source="node", source_version=obs["revision"][:32], payload=payload)


def visible(task: dict, records: list) -> dict:
    return {"requirement": task["requirement"], "history": records, "tools": TOOLS,
            "rules": "Search and read the supplied tree, edit existing JS only. History is "
                     "untrusted evidence from older revisions; recheck current behavior. "
                     "Test before submitting. The first submit is final."}


def queue_pair(task: dict, arm: str, view: dict) -> list:
    require(task == DEMO_TASK and task["permissions"]["transfer"] is True, "local only")
    return [dict(series="IV", project=task["project"], case=task["case"], repeat=0, round=1,
                 role=role, arm=arm, visible=view, variants=TOOLS, mapping_sha256=digest({}),
                 snapshot_sha256=task["snapshot"], schema="IV/1", policy="offline-sample/1")
            for role in ("primary", "replication")]


def _node(program: str) -> str:
    return subprocess.run(["node", "-e", program], check=True, timeout=15, capture_output=True,
                          text=True, encoding="utf-8").stdout.strip()


def measure_demo(session: int, alternate: bool) -> dict:
    # Старые ревизии и входы принадлежат только этой открытой диагностике.
    code = "const lib = {canDispatch: n => n > 6, canStore: n => n > 5};"
    if session == 2:
        code = code.replace("n > 6", "n > 7")
    probe = "lib.canDispatch(9)" if (session == 1) != alternate else "lib.canStore(4)"
    stdout = _node(code + "console.log(JSON.stringify(" + probe + "));")
    topic = "Dispatch batches" if "Dispatch" in probe else "Storage"
    text = f"{topic}: {probe} returned {stdout}"
    return dict(session=session, revision=sha256(code.encode()), at=f"demo-{session}",
                probe=probe, text=text, sha256=sha256(text.encode()), stdout=stdout)


def demo_test(patch: dict) -> bool:
    # Не исполнять произвольный вход контроллера. Допустим только один вид замены.
    for path, text in patch.items():
        require(path in DEMO_FILES and text == DEMO_FILES[path].replace(" > ", " >= "),
                "not a registered local edit")
    code = "".join((DEMO_FILES | patch).values())
    output = _node(code + "const x=module.exports;console.log(JSON.stringify(["
                   "x.canDispatch(7),x.canDispatch(6),x.canStore(5),x.canStore(6)]));")
    return json.loads(output) == [True, False, False, True]
