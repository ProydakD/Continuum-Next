"""Офлайн-проверка закрытых журналов их собственным исполнителем. Не запускает участников."""
import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

BASE = Path(__file__).resolve().parents[1]
MODULE = "experiments.continuum3_v3"
ARCHIVES = {
    "smoke-source.zip": "b6b170ae63fbde428b0bc2a177f9533f8efa090add5c2bee96fa1a838473f328",
    "source.zip": "51a79f554bb40cd197848f30238fdd341ae8abefe74762507244863d3d223b7e",
}
GROUPS = ("smoke", "open", "selection", "pilot", "estimate", "check", "acceptance", "clearance")


def frozen(group, jobs=2):
    if group not in GROUPS:
        raise ValueError("no other operations are permitted")
    archive = BASE / ("smoke-source.zip" if group == "smoke" else "source.zip")
    if sha256(archive.read_bytes()).hexdigest() != ARCHIVES[archive.name]:
        raise ValueError("source archive drift")
    args = [MODULE, "audit", BASE / group, "--jobs", str(jobs)]
    if group in ("pilot", "estimate", "check"):
        args = [MODULE + ".pilot", "audit" if group == "pilot" else group, BASE / "pilot"]
    if group == "acceptance":
        if not (BASE / "checks/acceptance.json.gz").is_file():
            raise ValueError("missing acceptance record")
        args = [MODULE, "acceptance", BASE / "checks"]
    if group == "clearance":
        args = [MODULE, "clearance", BASE, "--reviews", BASE / "checks/V1/report.md",
                BASE / "checks/V2/report.md", "--jobs", str(jobs)]
    with tempfile.TemporaryDirectory(prefix="c3-archive-") as tmp:
        with ZipFile(archive) as source:
            source.extractall(tmp)
        return subprocess.check_output([sys.executable, "-E", "-B", "-X", "utf8", "-m", *args], cwd=tmp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=GROUPS)
    parser.add_argument("--jobs", type=int, default=2, choices=range(1, 5))
    args = parser.parse_args()
    sys.stdout.buffer.write(frozen(args.group, args.jobs))
