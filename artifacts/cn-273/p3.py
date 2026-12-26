"""Запуск исторической панели на 2.7.2 и 2.7.3, с проверкой обеих против одной опоры."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

from run_record import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "wheel", "work", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    version = args.wheel.name.split("-")[1]
    if version not in ("2.7.2", "2.7.3"):
        raise ValueError(version)
    args.out.mkdir(parents=True)
    old = args.repo / "artifacts/cn-272/p3/recheck.py"
    source = old.read_bytes()
    marker = b'choices=("2.7.1", "2.7.2")'
    if source.count(marker) != 1:
        raise ValueError("driver changed")
    driver = args.out / "adapter.py"
    driver.write_bytes(source.replace(marker, b'choices=("2.7.1", "2.7.2", "2.7.3")'))
    print("archived driver", hashlib.sha256(source).hexdigest())
    result = run(args.out / "p3", [sys.executable, "-I", "-B", "-X", "utf8", driver,
                                   "--repo", args.repo, "--wheel", args.wheel,
                                   "--version", version, "--out", args.work])
    for pattern in ("*.stdout", "*.stderr", "*.exit", "identity.json", "comparison.json", "public/manifest.json",
                    "public/complete.json", "public/plan.json"):
        for path in args.work.glob(pattern):
            shutil.copyfile(path, args.out / path.name)
    result.check_returncode()
    print(json.loads((args.out / "comparison.json").read_bytes())["changed"])


if __name__ == "__main__":
    main()
