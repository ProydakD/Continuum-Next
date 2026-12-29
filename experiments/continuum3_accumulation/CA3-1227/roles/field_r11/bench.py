"""Container-only runner for the r11 custodian. Explicit setup, smoke and batch modes."""
import argparse
import base64
import gzip
import re
import subprocess
from common import HERE, PRIVATE, clean_env, encode, lines, now, read, registered, save, sha
from assemble import packet
from judge import assess, smoke_ok

IMAGE = "node:24.24.0-bookworm-slim"
VERIFY_ON = (5, 9, 53)
FLAGS = [
    "--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
    "--security-opt=no-new-privileges", "--pids-limit=128", "--user=65534:65534",
    "--cpus=1", "--memory=1536m", "--memory-swap=1536m",
    "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=96m", "--entrypoint=node", "-i", "--rm",
]
FROZEN = [
    "registration.json", "registration.md", "screen.py", "common.py", "title-review.txt",
    "screen.json", "screen.jsonl", "bootstrap.json", "fetch_bootstrap.py",
    "method.md", "selection.jsonl", "assemble.py", "judge.py", "diagnose.cjs", "bench.py",
]


def files():
    return {p:sha((HERE / p).read_bytes()) for p in FROZEN} | {
        "controls":sha((PRIVATE / "controls.py").read_bytes()),
        "prepared_transitions":sha((PRIVATE / "prepared-transitions.jsonl").read_bytes()),
        "screen_transitions":sha((PRIVATE / "lead-transitions.jsonl").read_bytes()),
    }


def verify_lock():
    registered()
    assert read(HERE / "lock.json")["source"] == files()


def local_image_id():
    response = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE], cwd=HERE, env=clean_env(),
        capture_output=True, timeout=30
    )
    if response.returncode:
        raise RuntimeError("local image lookup failed; no pull requested")
    value = response.stdout.decode("ascii").strip()
    assert re.fullmatch(r"sha256:[a-f0-9]{64}", value)
    return value


def run_container(material, image_id, driver):
    packed = base64.b64encode(gzip.compress(encode(material), compresslevel=2, mtime=0))
    script = driver + b'\nrun("' + packed + b'").catch(()=>{process.exitCode=2});\n'
    cmd = ["docker", "run", *FLAGS, image_id, "--max-old-space-size=960", "-"]
    ts = now()
    proc = subprocess.run(cmd, cwd=HERE, env=clean_env(), input=script, capture_output=True)
    metadata = dict(started=ts, ended=now(), image=image_id, script=sha(script), driver=sha(driver),
                    command=sha(encode(cmd)), exit=proc.returncode, stderr_bytes=len(proc.stderr),
                    stderr_sha256=sha(proc.stderr), stdout_sha256=sha(proc.stdout))
    if proc.returncode:
        return metadata, dict(infra=dict(reason="container_exit"))
    try:
        import json
        result = json.loads(proc.stdout)
        assert result["version"] == "v24.24.0" and isinstance(result["results"], list)
    except (ValueError, KeyError, TypeError, AssertionError):
        return metadata, dict(infra=dict(reason="bad_runner_output"))
    return metadata, result


def entries():
    return [r for r in lines("selection", HERE) if r["status"] == "prepared"]


def run_one(entry, image_id, smoke, campaign):
    rank = entry["rank"]
    driver_file = HERE / ("diagnose.cjs" if campaign == "first" else f"diagnose-{campaign}.cjs")
    driver = driver_file.read_bytes()
    target = HERE / "receipts" / campaign / ("setup" if smoke else "trial") / f"{rank:03}.json"
    raw_path = PRIVATE / "runs" / campaign / ("setup" if smoke else "trial") / target.name
    if target.exists():
        receipt = read(target)
        assert receipt["driver"] == sha(driver) and receipt["image"] == image_id
        assert receipt["raw"] == sha(raw_path.read_bytes())
        return receipt["summary"]
    if not smoke:
        for index in VERIFY_ON:
            setup = read(target.parent.parent / "setup" / f"{index:03}.json")
            assert setup["summary"]["smoke"] and setup["driver"] == sha(driver) and setup["image"] == image_id
    print("start", campaign, "setup" if smoke else "trial", rank, now(), flush=True)
    metadata, raw = run_container(packet(entry, smoke=smoke), image_id, driver)
    save(raw_path, encode(raw))
    result = dict(rank=rank, smoke=smoke_ok(raw)) if smoke else assess(entry, raw)
    receipt = dict(**metadata, raw=sha(encode(raw)), summary=result, original=entry["judge"],
                   effective=sha(encode([entry["judge"], sha(driver), image_id, FLAGS])))
    save(target, encode(receipt))
    print("done", rank, result.get("status",result.get("smoke")), raw.get("ms"), now(), flush=True)
    if not result.get("smoke",True) or result.get("status") == "infra":
        print([r.get("infra") or [t.get("infra") for t in r["trials"]] for r in raw.get("results",[])],
              flush=True)
        if "infra" in raw:
            print(raw["infra"], metadata["exit"], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["freeze","verify","smoke","trial"])
    parser.add_argument("--campaign", default="first")
    parser.add_argument("--through", default=60, type=int)
    args = parser.parse_args()
    if args.action == "freeze":
        registered()
        assert not (HERE / "lock.json").exists()
        save(HERE / "lock.json", encode(dict(utc=now(), source=files())))
        print("frozen", sha((HERE / "lock.json").read_bytes()))
        return
    verify_lock()
    if args.action == "verify":
        print("lock verified")
        return
    assert re.fullmatch("[a-z][a-z0-9]{0,20}", args.campaign)
    dest = HERE / "receipts" / args.campaign
    live_id = local_image_id()
    if args.campaign != "first":
        assert (HERE / ("note-" + args.campaign + ".md")).is_file()
    save(dest / "environment.json", encode(dict(image=IMAGE, id=live_id, flags=FLAGS, lock=sha((HERE/"lock.json").read_bytes()))))
    for entry in entries():
        if args.action == "smoke":
            if entry["rank"] not in VERIFY_ON:
                continue
        elif entry["rank"] > args.through:
            break
        result = run_one(entry, live_id, args.action == "smoke", args.campaign)
        if result.get("status") == "infra":
            print("pause after infrastructure failure")
            break


if __name__ == "__main__":
    main()
