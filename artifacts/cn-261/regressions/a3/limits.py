"""Прямое сравнение preview и accept на двух срезах; пишет только во временные каталоги."""
import sys
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, sys.argv[1])
from continuum_next import Store, ConflictError, contracts
from continuum_next.contracts import MANIFEST, preview, accept

def run(root, count, shared=False, implicit=False):
    leaf = dict(type="integer", minimum=0)
    schema = dict(type="object", required=["volume"], properties=dict(volume=leaf))
    response = dict(description="OK", content={"application/json": dict(schema=schema)})
    doc = dict(openapi="3.1.1", paths={"/line": dict(get=dict(responses={"200": response}))})
    (root / "openapi.json").write_bytes(json.dumps(doc).encode())
    target = dict(id="line", module="u0.mjs", export="select", argument=0, input="GET /line 200 application/json")
    targets = [target]
    for i in range(count):
        ref = f"./u{i+1}" if implicit and i==0 else f"./u{i+1}.mjs"
        code = ("export function select(row) { return row.volume; }" if i == count - 1
                else f"export {{select}} from '{ref}';")
        (root / f"u{i}.mjs").write_bytes(code.encode())
    if shared:
        (root / "another.mjs").write_bytes(b"export {select} from './u1.mjs';")
        targets.append(dict(target, id="sibling", module="another.mjs"))
    path = root / "synthetic.db"
    report = preview(root, targets)
    issue = report["groups"]["line"].get("issue")
    present = {f.name for f in root.iterdir()}
    args = dict(db_path=path, digest=report["digest"])
    try:
        result = accept(root, targets, **args)
    except (ValueError, ConflictError) as exc:
        refusal = type(exc).__name__ + ": " + str(exc)
        repeat = None
    else:
        refusal = None
        before = Store(path).audit()
        again = accept(root, targets, **args)
        repeat = again == result and Store(path).audit() == before
    additions = sorted({f.name for f in root.iterdir()} - present)
    row = dict(modules=count, shared=shared, implicit=implicit, sources=len(report["manifest"]["sources"]),
               ready=report["ready"], issue=issue, refusal=refusal, files_created=additions, repeat=repeat,
               events=Store(path).audit()["events"] if path.is_file() else 0)
    print(json.dumps(row, sort_keys=True))
    if sys.argv[2] == "after":
        if count <= 16:
            assert report["ready"] and repeat and row["events"] == 3 * len(targets)
        else:
            assert not report["ready"] and issue["modules"] == count and issue["limit"] == 16
            assert refusal.startswith("ConflictError:") and not additions

print(json.dumps(dict(contracts_sha256=sha256(Path(contracts.__file__).read_bytes()).hexdigest())))
for args in ((15,), (16,), (16,True), (17,), (18,), (17,False,True)):
    with TemporaryDirectory() as root:
        run(Path(root), *args)
