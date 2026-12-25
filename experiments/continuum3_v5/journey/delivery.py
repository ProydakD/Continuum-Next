"""Проверка реального JS-файла, стандартной разницы и отката отдельной копии."""

import json
import os
import shutil
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import judge
from .common import HERE, canonical, check, execute, write


def _program(name):
    candidate = shutil.which(name)
    if candidate:
        return candidate
    if os.name == "nt" and shutil.which("git"):
        root = Path(shutil.which("git")).resolve().parents[1]
        installed = root / ("bin/sh.exe" if name == "sh" else "usr/bin/patch.exe")
        if installed.is_file():
            return str(installed)
    raise RuntimeError(f"requires {name} in PATH or Git for Windows")


def _sha(data):
    return sha256(data).hexdigest()


def deliver(root, modified):
    source = (HERE / "tariff.cjs").read_bytes()
    target = (modified / "tariff.cjs").read_bytes()
    diff = (modified / "tariff.patch").read_bytes()
    rollback = (b'#!/bin/sh\nset -eu\n[ "$#" -eq 1 ] || exit 64\n'
                b'cat > "$1" <<\'BASELINE_CJS\'\n' + source + b"BASELINE_CJS\n")
    check(source.endswith(b"\n") and b"\r" not in source, "expected LF fixture")
    root.mkdir()
    write(root / "tariff.cjs", target)
    write(root / "tariff.patch", diff)
    write(root / "ROLLBACK.sh", rollback)
    (root / "ROLLBACK.sh").chmod(0o755)
    write(root / "grid.cjs", (HERE / "grid.cjs").read_bytes())
    proof = dict(symbol="tariff.mainMax,tariff.isleMax", unchanged="tariff.kmUnit",
                 input="grid.cjs", original_sha256=_sha(source), modified_sha256=_sha(target),
                 diff_sha256=_sha(diff), rollback_sha256=_sha(rollback), runs=[])
    summary = {}
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        for name in ("grid.cjs", "tariff.patch", "ROLLBACK.sh"):
            shutil.copyfile(root / name, work / name)
        file = work / "tariff.cjs"
        write(file, source)

        def invoke(label, cmd):
            _, out, err = execute([_program(cmd[0]), *cmd[1:]], root=work)
            proof["runs"].append(dict(command=cmd, label=label, exit=0, stdout=out.decode(),
                                      stderr=err.decode(), sha256=_sha(file.read_bytes())))
            if cmd[0] == "node":
                summary[label] = judge.grid_result(json.loads(out))

        grid = ["node", "grid.cjs", "./tariff.cjs"]
        invoke("BASELINE", grid)
        invoke("apply", ["patch", "-p1", "-i", "tariff.patch"])
        check(file.read_bytes() == target, "patch mismatch")
        invoke("MODIFIED", grid)
        invoke("restore", ["sh", "ROLLBACK.sh", "tariff.cjs"])
        check(file.read_bytes() == source, "rollback mismatch")
        invoke("ROLLBACK", grid)
        invoke("reapply", ["patch", "-p1", "-i", "tariff.patch"])
        check(file.read_bytes() == target, "reapply mismatch")
    check(summary["BASELINE"] == summary["ROLLBACK"]
          and summary["BASELINE"]["failed"] == 54 and summary["MODIFIED"]["failed"] == 0,
          "unexpected regression grid")
    proof["summary"] = summary
    write(root / "VERIFICATION.txt", canonical(proof) + b"\n")
    for name in ("tariff.cjs", "tariff.patch", "ROLLBACK.sh", "VERIFICATION.txt"):
        check((root / name).read_bytes(), "missing evidence: " + name)
    check((HERE / "tariff.cjs").read_bytes() == source and (root / "tariff.cjs").read_bytes() == target,
          "original or final artifact changed")
    return summary
