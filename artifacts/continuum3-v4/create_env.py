"""Развернуть только локальный кэш зависимостей для чтения финала. Без pip и сети."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import venv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline import ROOT, BUNDLE, extract, read, require, resolve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new venv outside checkout")
    parser.add_argument("--archives", type=Path, default=Path(os.environ.get("LOCALAPPDATA", ".")) / BUNDLE)
    args = parser.parse_args()
    target = args.out.resolve()
    require(not target.is_relative_to(ROOT.parents[1]) and not target.exists(), "need new external path")
    runtime = read(ROOT / "data/replay-runtime.json")
    require(sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 13)
            and sysconfig.get_platform() == runtime["system"] and not sysconfig.get_config_var("Py_GIL_DISABLED"),
            "CPython 3.13 x64 Windows required; do not install this cache on other platforms")
    package = resolve(runtime["archive"], args.archives)
    target.mkdir(parents=True, exist_ok=False)
    venv.EnvBuilder(with_pip=False, system_site_packages=False).create(target)
    extract(package, target / "Lib/site-packages")
    py = target / "Scripts/python.exe"
    code = ("from importlib.metadata import distributions; import json, numpy, regex, tiktoken; "
            "print(json.dumps(sorted(d.metadata['Name'].lower().replace('-', '_')+'-'+d.version "
            "for d in distributions())))")
    import json
    packages = json.loads(subprocess.check_output([py, "-I", "-B", "-X", "utf8", "-c", code]))
    require(packages == runtime["distributions"], "unexpected package set")
    print("New offline interpreter ready: Scripts/python.exe; no API client or credentials")


if __name__ == "__main__":
    main()
