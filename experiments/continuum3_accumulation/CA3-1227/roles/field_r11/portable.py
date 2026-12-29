"""Bundle or verify one closed replay without extracting files to the host.

Only --run executes Docker. No system or network installation. The case is never public.
"""
import argparse
import base64
import gzip
from hashlib import sha256
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile


def digest(content):
    return sha256(content).hexdigest()


def encode(record):
    return (json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def pack(campaign):
    from assemble import materialize, packet, COMPILER, GEN
    from bench import entries, verify_lock
    from common import HERE, PRIVATE, batch, lines, read, save
    verify_lock()
    observations = lines("results-"+campaign, HERE)
    good = [r for r in observations if r["status"]=="stable_triplet" and r["caveat"] is None]
    if not good:
        raise ValueError("no direct verified case")
    # Prefer the compact parser case already materialized in the private folder.
    chosen = next((r for r in good if r["rank"]==9), good[0])
    entry = next(r for r in entries() if r["key"] == chosen["key"])
    case = PRIVATE / "cases" / entry["key"]
    meta = read(case / "meta.json")
    hidden = read(case / "hidden.json")
    receipt = read(HERE / "receipts" / campaign / "trial" / f"{entry['rank']:03}.json")
    assert receipt["summary"]["status"] == "stable_triplet"
    driver = "diagnose.cjs" if campaign == "first" else "diagnose-"+campaign+".cjs"
    data = {n:(case/n).read_bytes() for n in ("task.txt","meta.json","hidden.json")}
    data["receipt.json"] = encode(receipt)
    data["diagnose.cjs"] = (HERE / driver).read_bytes()
    data["bootstrap/typescript.js"] = (PRIVATE / "bootstrap/typescript.js").read_bytes()
    data["bootstrap/LICENSE.txt"] = (PRIVATE / "bootstrap/LICENSE.txt").read_bytes()
    for path, body in materialize(meta["objects"]).items():
        data["visible/"+path] = body
    for path, body in materialize(hidden["historical_fix"]).items():
        data["hidden/reference/"+path] = body
    item = hidden["pair_input"]
    data["hidden/"+item["path"]] = batch([item["oid"]],True)[item["oid"]]
    for path,desc in hidden["baseline"].items():
        if isinstance(desc,dict):
            data["hidden/"+path] = batch([desc["oid"]],True)[desc["oid"]]
    material = packet(entry)
    del material["bootstrap"],material["libs"]
    material["generated"] = material.pop("checker")["/"+COMPILER+GEN]
    material["alternatives"].pop("reference")
    material["alternatives"].pop("wrong")
    data["template.json"] = encode(material)
    data["manifest.json"] = encode({n:digest(body) for n,body in data.items()})
    target = io.BytesIO()
    with tarfile.open(fileobj=target,mode="w",format=tarfile.PAX_FORMAT) as tar:
        for name, body in sorted(data.items()):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            info.mode = 0o400
            info.mtime = 0
            tar.addfile(info,io.BytesIO(body))
    packed = gzip.compress(target.getvalue(),compresslevel=5,mtime=0)
    dest = PRIVATE / "portable" / (entry["key"] + ".tar.gz")
    check(packed, digest(packed))
    save(dest, packed)
    info = dict(key=entry["key"], campaign=campaign, rank=entry["rank"], sha256=digest(packed), bytes=len(packed))
    save(HERE / "portable.json",encode(info))
    print(info)


def check(packed, expected, run=False):
    """The read path needs only this script, the archive, a pinned digest and (for --run) Docker."""
    if digest(packed) != expected or len(packed)>12_000_000:
        raise ValueError("archive digest or size")
    contents = {}
    with tarfile.open(fileobj=io.BytesIO(packed), mode="r:gz") as tar:
        for info in tar:
            name = PurePosixPath(info.name)
            if (not info.isfile() or name.is_absolute() or ".." in name.parts or
                    info.name in contents or info.size > 12_000_000):
                raise ValueError("archive entry")
            contents[info.name] = tar.extractfile(info).read()
    assert json.loads(contents.pop("manifest.json")) == {n:digest(v) for n,v in contents.items()}
    material = json.loads(contents["template.json"])
    meta = json.loads(contents["meta.json"])
    hidden = json.loads(contents["hidden.json"])
    receipt = json.loads(contents["receipt.json"])
    assert digest(contents["task.txt"]) == meta["task"]
    assert digest(encode(hidden)+encode(meta["environment"])) == meta["judge"] == receipt["original"]
    assert digest(contents["bootstrap/typescript.js"]) == meta["environment"]["bootstrap"]
    assert digest(contents["diagnose.cjs"]) == receipt["driver"]
    assert receipt["summary"]["status"] == "stable_triplet"
    assert hidden["probes"] == material["tests"] and material["repeats"] == 3
    for path, h in meta["visible"].items():
        assert digest(contents["visible/"+path]) == h
    assert digest(contents["hidden/"+hidden["pair_input"]["path"]]) == hidden["pair_input"]["sha256"]
    for path,desc in hidden["baseline"].items():
        if isinstance(desc,dict):
            assert digest(contents["hidden/"+path]) == desc["sha256"]
    material["checker"] = {
        "/"+p:contents["visible/"+p].decode("utf-8-sig") for p in meta["visible"]
        if p.startswith("src/compiler/") and p.endswith(".ts")
    }
    material["checker"]["/src/compiler/diagnosticInformationMap.generated.ts"] = material.pop("generated")
    material["libs"] = {
        "/lib."+p.split("/")[-1]:contents["visible/"+p].decode("utf-8-sig") for p in meta["visible"]
        if p.startswith("src/lib/") and p.endswith(".d.ts")
    }
    material["bootstrap"] = contents["bootstrap/typescript.js"].decode("utf-8-sig")
    rule = hidden["mutation"]
    reference = {p:contents["hidden/reference/"+p] for p in meta["allowed"]}
    broken = dict(reference)
    body = broken[rule["path"]]
    eol = b"\r\n" if b"\r\n" in body else b"\n"
    old,new = [rule[k].encode().replace(b"\n", eol) for k in ("old","new")]
    assert body.count(old) == rule["count"]
    broken[rule["path"]] = body.replace(old,new)
    for name, changed in (("reference",reference),("wrong",broken)):
        assert {k:digest(v) for k,v in changed.items()} == hidden[name]
        material["alternatives"][name] = {"/"+p:v.decode("utf-8-sig") for p,v in changed.items()}
    compressed = gzip.compress(encode(material),compresslevel=2,mtime=0)
    script = contents["diagnose.cjs"] + b'\nrun("' + base64.b64encode(compressed) + b'").catch(()=>{process.exitCode=2});\n'
    assert digest(script) == receipt["script"]
    image = receipt["image"]
    assert re.fullmatch("sha256:[0-9a-f]{64}", image)
    cmd = ["docker", "run", "--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
           "--security-opt=no-new-privileges", "--pids-limit=128", "--user=65534:65534",
           "--cpus=1", "--memory=1536m", "--memory-swap=1536m",
           "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=96m", "--entrypoint=node", "-i", "--rm",
           image, "--max-old-space-size=960", "-"]
    assert digest(encode(cmd)) == receipt["command"]
    print("verified portable replay input", receipt["script"], "image", image)
    if run:
        env = {k:os.environ[k] for k in ("PATH","SystemRoot","WINDIR","PATHEXT") if k in os.environ}
        response = subprocess.run(cmd, input=script, env=env, capture_output=True, check=True)
        actual = json.loads(response.stdout)
        assert [r["name"] for r in actual["results"]] == ["parent","reference","wrong"]
        for result in actual["results"]:
            name = result["name"]
            assert result["prepared"] == receipt["summary"]["prepared"][name]
            assert len(result["trials"]) == 3
            assert all(digest(encode(t)) == receipt["summary"]["trial_sha256"][name] for t in result["trials"])
        print("portable runtime replay: 9/9 observations matched")


def main():
    if not __debug__:
        raise RuntimeError("verification requires assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("--pack")
    parser.add_argument("--file",type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--run",action="store_true")
    args = parser.parse_args()
    if args.pack:
        assert re.fullmatch("[a-z][a-z0-9]{0,20}",args.pack)
        pack(args.pack)
    elif args.file and args.sha256:
        check(args.file.read_bytes(),args.sha256,run=args.run)
    else:
        parser.error("use --pack CAMPAIGN or --file FILE --sha256 HASH [--run]")


if __name__ == "__main__":
    main()
