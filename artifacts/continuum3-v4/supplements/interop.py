"""Автономно повторить штатные тесты импорта на синтетических данных и wheel 2.7.1."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import venv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from offline import BUNDLE, ROOT, RC, WHEEL, extract, read, require, resolve, verified


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new directory outside checkout")
    parser.add_argument("--archives", type=Path, default=Path(os.environ.get("LOCALAPPDATA", ".")) / BUNDLE)
    args = parser.parse_args()
    base = args.out.resolve()
    require(not base.is_relative_to(ROOT.parents[1]) and not base.exists(), "need new external directory")
    record = read(ROOT / "data/interop.json")
    require(sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 13)
            and sysconfig.get_platform() == record["system"] and not sysconfig.get_config_var("Py_GIL_DISABLED"),
            "CPython 3.13 x64 Windows required")
    core = read(ROOT / "core.json")
    require(record["wheel"] == core["wheel"], "wrong core")
    archive = resolve(record["archive"], args.archives)
    verified(ROOT / "logs/interop-versions.stdout", record["installed_versions"])
    base.mkdir(parents=True, exist_ok=False)
    extract(archive, base)
    fixture = base / "fixture"
    for name, digest in record["fixture"].items():
        verified(fixture / name, digest)
    extract(verified(RC / "wheel" / WHEEL, core["wheel"]), fixture)
    for name, digest in core["modules"].items():
        verified(fixture / name, digest)
    isolated = base / "runtime"
    venv.EnvBuilder(with_pip=False, system_site_packages=False).create(isolated)
    site = isolated / "Lib/site-packages"
    for part in (base / "site").iterdir():
        require(not (site / part.name).exists(), "unexpected virtual environment")
        part.rename(site / part.name)
    py = isolated / "Scripts/python.exe"
    profile = base / "home"
    profile.mkdir()
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "SYSTEMDRIVE",
                            "PROGRAMFILES", "PROGRAMFILES(X86)", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}}
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        env[key] = str(profile)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1",
               HF_HUB_OFFLINE="1", ANONYMIZED_TELEMETRY="False")
    run = subprocess.run([py, "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", "tests",
                          "-p", "test_mempalace*.py", "-v"], env=env, cwd=fixture, capture_output=True)
    sys.stdout.buffer.write(run.stdout)
    sys.stderr.buffer.write(run.stderr)
    require(run.returncode == 0 and b"test_isolated_palace_matches_full_mcp_records" in run.stderr
            and b"Ran 15 tests" in run.stderr and b"skipped" not in run.stderr,
            "incomplete interop tests")
    print("Synthetic interop: 15/15, no live server or user database")


if __name__ == "__main__":
    main()
