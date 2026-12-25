"""Дополнительный полный тест фиксированного ядра 2.7.1 в Ubuntu (WSL), без pip."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import venv
from zipfile import ZipFile


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check(ok, why):
    if not ok:
        raise ValueError(why)


def main(source, patch, inventory, wheels, node=None, numpy=None):
    check(sha(wheels) == "e41f194be9cd572d86141f642ba7dbedff6480189c0cf4daa31f10c5537d0ce1", "dependencies")
    check(sha(patch) == "0072a7cb704144cc5e208e89243e88a76899541369afbcce71d79d4f3c98b5bd", "release")
    state = json.loads(inventory.read_bytes())
    print("Source archive:", sha(source), "release:", sha(patch), "deps:", sha(wheels))
    with tempfile.TemporaryDirectory(prefix="c271-full-") as work:
        root = Path(work)
        src = root / "src"
        src.mkdir()
        with tarfile.open(source) as tar:
            check(tar.pax_headers.get("comment") == state["base"] ==
                  "7940fff141ddd054cd996d32508b098edc7d7456", "wrong archive revision")
            check(all(m.isfile() or m.isdir() for m in tar), "unsupported input")
            tar.extractall(src, filter="data")
        venv.EnvBuilder(with_pip=False).create(root / "venv")
        py = root / "venv/bin/python"
        env = dict(PATH=str(py.parent) + ":/usr/bin:/bin", HOME=work, PYTHONNOUSERSITE="1",
                   PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", LC_ALL="C.UTF-8",
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")
        packages = Path(subprocess.check_output([py, "-I", "-B", "-c",
                        "import sysconfig;print(sysconfig.get_path('purelib'))"], cwd=work, env=env, text=True).strip())
        check(packages.resolve().is_relative_to(root), "not a temporary package location")
        with ZipFile(wheels) as archive:
            archive.extractall(packages)
        if node is not None or numpy is not None:
            check(node and numpy, "both optional packages required")
            check(sha(node) == "472655581fb851559730c48763e0c9d3bc25975c59d518003fc0849d3e4ba0f6", "Node")
            check(sha(numpy) == "2731de37fad89504baa3d2fa66231113be065d4bbec503b720f5aa83ad953cc9", "NumPy")
            with ZipFile(numpy) as library:
                library.extractall(packages)
            binary = py.parent / "node"
            with tarfile.open(node, "r:xz") as archive:
                item = archive.getmember("node-v24.15.0-linux-x64/bin/node")
                check(item.isfile(), "Node binary")
                with archive.extractfile(item) as stream, binary.open("xb") as target:
                    for part in iter(lambda: stream.read(1024 * 1024), b""):
                        target.write(part)
            binary.chmod(0o755)
            subprocess.run([binary, "--version"], cwd=src, env=env, check=True)
            subprocess.run([py, "-I", "-B", "-c", "import numpy;print(numpy.__version__)"],
                           cwd=src, env=env, check=True)
        for side in ("old", "new"):
            for name, pair in state["files"].items():
                item = src / name
                check(item.resolve().is_relative_to(src), "not a source file")
                check((sha(item) if item.exists() else None) == pair[side], name)
            if side == "old":
                for flags in (["--check"], []):
                    subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--whitespace=error-all",
                                    *flags, patch], cwd=src, env=env, check=True)
        for args in (["-c", "import sys,continuum_next as c,mcp,shutil;from importlib.metadata import version;"
                       "print(sys.version,c.__version__,version('mcp'),shutil.which('node'));assert c.__version__=='2.7.1'"],
                     ["-m", "unittest", "discover", "-s", "tests", "-v"]):
            print("command:", *args, flush=True)
            test = subprocess.run([py, "-B", "-X", "utf8", *args], cwd=src, env=env, capture_output=True)
            sys.stdout.buffer.write(test.stdout.replace(work.encode(), b"%TEMP%"))
            sys.stderr.buffer.write(test.stderr.replace(work.encode(), b"%TEMP%"))
            print("exit:", test.returncode, flush=True)
            if test.returncode:
                raise SystemExit(test.returncode)


if __name__ == "__main__":
    main(*(Path(x).resolve() for x in sys.argv[1:]))
