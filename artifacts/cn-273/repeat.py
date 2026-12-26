"""После распаковки архива поставки: python -B artifacts/cn-273/repeat.py --out <new>."""
import argparse
from pathlib import Path
import sys
import zipfile

from run_record import run


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kit", type=Path, default=ROOT / ".work/CN273-T6")
    parser.add_argument("--archive", type=Path, default=ROOT / "baseline-2.7.2.zip")
    parser.add_argument("--bash", default="bash")
    parser.add_argument("--full", action="store_true", help="demo, focused, full, P3/1 и масштаб")
    parser.add_argument("--interop", type=Path, help="Дополнительные прогоны Linux Docker и offline interop")
    args = parser.parse_args()
    out, kit, archive = (p.resolve() for p in (args.out, args.kit, args.archive))
    out.mkdir(parents=True)
    wheel, = (HERE / "accepted/wheel").glob("*.whl")
    before = out / "base"
    with zipfile.ZipFile(archive) as source:
        source.extractall(before)
    after = out / "stages/transaction/copy"
    old, = (before / "artifacts/cn-272/accepted/wheel").glob("*.whl")
    isolated = out / "unpacked"
    with zipfile.ZipFile(wheel) as package:
        package.extractall(isolated)
    failures = []

    def step(tag, *argv):
        code = run(out / "log" / tag, [sys.executable, "-B", "-X", "utf8", *argv], cwd=out).returncode
        if code:
            failures.append((tag, code))

    step("before", HERE / "check.py", "before", "--repo", before, "--kit", kit, "--out", out / "before")
    step("stages", HERE / "verify.py", "--repeat", out / "stages", "--archive", archive,
         "--kit", kit, "--bash", args.bash)
    for name, folder in (("source", after), ("wheel", isolated)):
        step(name + "-interfaces", "-I", HERE / "roles/fix_tests/interfaces.py", "--repo", folder)
        step(name + "-pairs", "-I", HERE / "roles/fix_tests/pairs.py", "--repo", folder, "--tests", after / "tests")
    for tree, package, tag in ((before, old, "base"), (after, wheel, "new")):
        if args.interop:
            step(tag + "-os", HERE / "platforms.py", "--repo", tree, "--interop", args.interop.resolve(),
                 "--out", out / f"{tag}-os")
        if args.full:
            step(tag + "-suite", HERE / "check.py", "suite", "--repo", tree, "--kit", kit,
                 "--out", out / f"{tag}-suite")
            step(tag + "-p3", HERE / "p3.py", "--repo", tree, "--wheel", package,
                 "--work", out / f"{tag}-work", "--out", out / f"{tag}-p3")
    if args.full:
        step("delta", HERE / "p3_delta.py", out / "base-work/public", out / "new-work/public")
        step("scale", "-I", "-S", HERE / "scale.py", "--base", old, "--new", wheel, "--kit", kit,
             "--out", out / "scale")
    print("failed:", failures)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
