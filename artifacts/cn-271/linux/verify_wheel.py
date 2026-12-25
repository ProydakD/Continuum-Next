"""Целевые тесты установленного 2.7.1 в новой временной среде Ubuntu/WSL."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import venv
from zipfile import ZipFile


def verify(wheel, dependencies, fixtures):
    wheel, dependencies, fixtures = map(Path, (wheel, dependencies, fixtures))
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != "b02116bd003b87ae827ecd5eef245e7fdbc6b0057bd49fd7328a9d66416aa136":
        raise RuntimeError("unexpected wheel")
    with tempfile.TemporaryDirectory(prefix="c271-") as work:
        root = Path(work)
        venv.EnvBuilder(with_pip=False).create(root / "venv")
        py = root / "venv/bin/python"
        env = dict(PATH=str(py.parent)+":/usr/bin:/bin", HOME=work, PYTHONNOUSERSITE="1",
                   PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", LC_ALL="C.UTF-8")
        packages = Path(subprocess.check_output([py, "-I", "-B", "-c",
                       "import sysconfig;print(sysconfig.get_path('purelib'))"], cwd=work, env=env, text=True).strip())
        if not packages.resolve().is_relative_to(root):
            raise RuntimeError("not a temporary environment")
        for source in (dependencies, wheel):
            with ZipFile(source) as archive:
                archive.extractall(packages)
        with ZipFile(fixtures) as archive:
            if any(not x.startswith(("tests/", "examples/")) for x in archive.namelist()):
                raise RuntimeError("fixture cannot supply product modules")
            archive.extractall(root)
        for args in [
            ["-I", "-c", "import sys,continuum_next as c,mcp;from importlib.metadata import version;from pathlib import Path;"
             "print(sys.version,c.__version__,version('mcp'));assert c.__version__=='2.7.1' and Path(c.__file__).is_relative_to(sys.prefix)"],
            ["-m", "unittest", "discover", "-v", "-s", "tests", "-p", "test_271*.py"],
            ["-m", "unittest", "discover", "-v", "-s", "tests", "-p", "test_261_scope.py"],
            ["-m", "examples.planning_session", "demo"],
        ]:
            print("command:", *args, flush=True)
            test = subprocess.run([py, "-B", "-X", "utf8", *args], cwd=work, env=env, capture_output=True)
            sys.stdout.buffer.write(test.stdout.replace(work.encode(), b"%TEMP%"))
            sys.stderr.buffer.write(test.stderr.replace(work.encode(), b"%TEMP%"))
            print("exit:", test.returncode, flush=True)
            if test.returncode:
                raise SystemExit(test.returncode)
            if b"skipped " in test.stderr or b"skipped=" in test.stderr:
                raise SystemExit("test skipped")


if __name__ == "__main__":
    verify(*sys.argv[1:])
