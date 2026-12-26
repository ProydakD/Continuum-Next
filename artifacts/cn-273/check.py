"""Запуск проверок в чистом дереве с сохранением раздельных потоков."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile


def utc():
    return datetime.datetime.now(datetime.UTC).isoformat()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "kit", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("stage", choices=("before", "after", "suite", "bundle"))
    args = parser.parse_args()
    root, kit, out = (p.resolve() for p in (args.repo, args.kit, args.out))
    out.mkdir(parents=True)
    failed = []
    py = [sys.executable, "-B", "-X", "utf8"]
    iso = py + ["-I", "-S"]

    def run(name, cmd, expected=0, ref=None):
        cmd = list(map(str, cmd))
        start = utc()
        res = subprocess.run(cmd, cwd=root, capture_output=True,
                             env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        log = dict(start=start, end=utc(), cwd=str(root), argv=cmd,
                   exit=res.returncode, expected=expected)
        for channel in ("stdout", "stderr"):
            raw = getattr(res, channel)
            (out / f"{name}.{channel}").write_bytes(raw)
            log[channel] = hashlib.sha256(raw).hexdigest()
        if ref:
            log["equal"] = json.loads(res.stdout) == json.loads((kit / "evidence" / ref).read_bytes())
        ok = res.returncode == expected and log.get("equal", True)
        if not ok:
            failed.append(name)
        (out / f"{name}.json").write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8", newline="\n")
        print(name, res.returncode, "OK" if ok else "ERROR", flush=True)

    if args.stage == "suite":
        run("demo", [*py, "-m", "examples.planning_session", "demo"])
        launch = [*py, "-m", "unittest", "discover", "-s", "tests", "-v"]
        run("focus", launch + ["-p", "test_2[67]*.py"])
        run("full", launch)
    elif args.stage == "bundle":
        run("bundle", [*iso, kit / "verify_bundle.py", "--repo", root])
    else:
        import tempfile
        wheel = args.wheel.resolve() if args.wheel else next((root / "artifacts/cn-272/accepted/wheel").glob("*.whl"))
        with tempfile.TemporaryDirectory() as td:
            with zipfile.ZipFile(wheel) as z:
                z.extractall(td)
            for label, base in (("repo", root), ("wheel272" if args.stage == "before" else "wheel273", td)):
                for stage in (["before", "after"] if args.stage == "before" else ["after"]):
                    for script, prefix in (("check_273", "fix-"), ("extra_273", "fix-extra-")):
                        name = f"{prefix}{label}-{stage}"
                        run(name, [*iso, kit / "tools" / (script + ".py"), "--repo", base, "--stage", stage],
                            int(stage != args.stage), name + ".json" if args.stage == "before" else None)
        run("accept", [*py, "-I", kit / "tools/accept.py", "--stage", args.stage,
                       "--repo", root, "--wheel", wheel])
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
