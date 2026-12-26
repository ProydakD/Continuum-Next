"""Проверка одной реальной копии исправленного клиента, вне цены решения."""

import json
import shutil
import subprocess
from pathlib import Path

from .common import PACKAGE, dump, environment, require, sha


def execute(work, argv):
    p = subprocess.run(argv, cwd=work, env=environment(), capture_output=True, timeout=60)
    return {"argv": argv, "stdout": p.stdout.decode(), "stderr": p.stderr.decode(),
            "exit": p.returncode}


def observe(work):
    result = execute(work, ["node", "fee.mjs", "--test"])
    result["client_sha256"] = sha((work / "client.json").read_bytes())
    return result


def prepare(work):
    shutil.copytree(PACKAGE / "project", work)
    baseline = observe(work)
    tests = json.loads(baseline["stdout"])["results"]
    require(baseline["exit"] == 1 and all(t["status"] == (404 if t["service"] == "north" else 200)
                                          for t in tests), "v2 regression not reproduced")
    return baseline


def verify(example, work, baseline):
    prior = json.loads((work / "client.json").read_bytes())
    modified = (example / "client.json").read_bytes()
    current = json.loads(modified)
    patch = [{"op": "test", "path": "/north", "value": prior["north"]},
             {"op": "replace", "path": "/north", "value": current["north"]}]
    dump(example / "client.patch.json", patch)
    rollback = example / "ROLLBACK.sh"
    original = (work / "client.json").read_text(encoding="utf-8").strip()
    rollback.write_bytes(("#!/bin/sh\nset -eu\n[ \"$#\" = 1 ] && [ -f \"$1\" ] || exit 2\n"
                          "printf '%s\\n' '" + original + "' > \"$1\"\n").encode())
    rollback.chmod(0o755)
    shutil.copyfile(rollback, work / "ROLLBACK.sh")
    (work / "client.json").write_bytes(modified)
    after = observe(work)
    shell = shutil.which("sh")
    if not shell:
        shell = str(Path(shutil.which("git")).parents[1] / "bin/sh.exe")
    restore = execute(work, [shell, "ROLLBACK.sh", "client.json"])
    restored = observe(work)
    require(after["exit"] == restore["exit"] == 0 and restored == baseline, "rollback differs")
    # Воспроизведение двух операций RFC 6902 на восстановленном клиенте.
    for op in json.loads((example / "client.patch.json").read_bytes()):
        key = op["path"].removeprefix("/")
        if op["op"] == "test":
            require(prior[key] == op["value"], "patch precondition")
        else:
            require(op["op"] == "replace" and key in prior, "bad patch")
            prior[key] = op["value"]
    dump(work / "client.json", prior)
    require(modified == (work / "client.json").read_bytes(), "patch mismatch")
    dump(example / "VERIFICATION.txt", {"field": "/north", "BASELINE": baseline,
         "MODIFIED": after, "restore": restore, "ROLLBACK": restored, "patch_reapplied": True,
         "fee_sha256": sha((work / "fee.mjs").read_bytes()),
         "rollback_sha256": sha(rollback.read_bytes()),
         "patch_sha256": sha((example / "client.patch.json").read_bytes())})
    for name in ("client.json", "client.patch.json", "VERIFICATION.txt", "ROLLBACK.sh"):
        require((example / name).read_bytes(), name)
