"""Проверить поставку V1/V2 в одноразовой копии только с открытыми и отборочными данными."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ARTIFACTS = HERE.parent.relative_to(ROOT)
CODE = Path("experiments/continuum3_v2")


def copy_inputs(dest):
    prereg = json.loads((HERE.parent / "prereg.json").read_bytes())
    files = [*ROOT.joinpath("continuum_next").glob("*.py"), ROOT / "experiments/__init__.py",
             *(ROOT / CODE / k for k in prereg["files"]), ROOT / CODE / "__init__.py",
             ROOT / CODE / "composition.py", *ROOT.joinpath(CODE, "candidates").glob("*.py"),
             HERE.parent / "prereg.json"]
    for source in files:
        target = dest / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    for split in ("open", "selection"):
        shutil.copytree(HERE.parent / split, dest / ARTIFACTS / split)


def verify(dest, script, result):
    shutil.copyfile(script, dest / script.name)
    subprocess.run([sys.executable, "-I", "-B", "-S", "-X", "utf8", script.name], check=True, cwd=dest,
                   stdout=subprocess.DEVNULL)
    generated = dest / result
    expected = script.parent / result
    if generated.read_bytes() != expected.read_bytes():
        raise ValueError(f"{result} differs from the archived run (recorded Python 3.13.9)")
    print(script.name, "OK", sha256(expected.read_bytes()).hexdigest(), flush=True)


def main():
    with tempfile.TemporaryDirectory() as work:
        dest = Path(work)
        copy_inputs(dest)
        for folder in ("repro", "combination"):
            with ZipFile(HERE / "V1" / (folder + ".zip")) as archive:
                for name in archive.namelist():
                    if Path(name).parent != Path(folder) or not name.endswith((".json", ".json.gz")):
                        raise ValueError("unexpected archive entry")
                    archive.extract(name, dest)
        verify(dest, HERE / "V1/compare.py", "comparison.json")
        subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", "-m", "experiments.continuum3_v2.composition",
                        "audit", "combination", "--selection", "repro"], cwd=dest, check=True)
    with tempfile.TemporaryDirectory() as work:
        dest = Path(work)
        copy_inputs(dest)
        verify(dest, HERE / "V2/check_v2.py", "result-v2.json")
        verify(dest, HERE / "V2/supplement.py", "supplement.json")


if __name__ == "__main__":
    main()
