"""SWE-Shift: офлайн-демо оригинальных оценщиков или пересчёт нормализованных пар."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from pathlib import Path

from .sandbox import digest, environment, ms, packed

REVISION = "2f3e555b8db8ed42bb1a4f4da6a83bc13ee6e1b7"
ARCHIVE = "e895070fe715d5003af2d5805d0dc29eb5f1a3107c8f899ed32c31ac6c1dffb7"
SCORER = """import json,sys,argparse
sys.path.insert(0,"src")
from swe_shift.onboarding import cmd_demo
from swe_shift.paper_metrics import score_paper_metrics
from swe_shift.paper_metrics_verify import verify_paper_metrics
from swe_shift.grouped_metrics import grouped_metrics
if sys.argv[1] == "demo":
    sys.exit(cmd_demo(argparse.Namespace(output=None)))
doc=json.load(sys.stdin)
score=score_paper_metrics(doc)
check=verify_paper_metrics(doc,score)
print(json.dumps(dict(status=check["status"],table2=score["table2"],groups=grouped_metrics(doc))))
"""


def demo(archive, python, normalized=None):
    if digest(archive.read_bytes()) != ARCHIVE:
        raise ValueError("unexpected SWE-Shift archive")
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as work, zipfile.ZipFile(archive) as source:
        root = Path(work).resolve()
        prefix = "SWE-Shift-" + REVISION + "/"
        families = Counter()
        for name in source.namelist():
            if not name.startswith(prefix) or name.endswith("/"):
                continue
            rel = name.removeprefix(prefix)
            if rel.startswith("cases/public/") and rel.endswith("/case.json"):
                families[rel.split("/")[2].split("-")[1]] += 1
            if (rel.startswith("src/swe_shift/") and rel.endswith(".py")
                    or rel.startswith("schemas/") and rel.endswith(".json")
                    or rel in ("benchmark/cluster-map.json", "profiles/benchmark.json", "catalog/scenarios.json")):
                target = (root / rel).resolve()
                if not target.is_relative_to(root):
                    raise ValueError("invalid archive path")
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(source.read(name))
        data = normalized.read_bytes() if normalized else b""
        run = subprocess.run([python, "-B", "-I", "-X", "utf8", "-c", SCORER,
                              "normalized" if data else "demo"],
                             input=data, capture_output=True, timeout=180, env=environment(root), cwd=root)
        if run.returncode:
            raise RuntimeError(run.stderr.decode("utf8", "replace")[-900:])
        return dict(commit=REVISION, archive_sha256=ARCHIVE, public_counts=families, executed_agent_arms=0,
                    normalized_sha256=digest(data) if data else None, official_model_result=False,
                    result=json.loads(run.stdout), elapsed_ms=ms(started), tokens=0, usd=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--normalized", type=Path)
    args = parser.parse_args()
    response = demo(args.archive, args.python.resolve(), args.normalized)
    with args.out.open("xb") as file:
        file.write(packed(response) + b"\n")
    print(response["result"]["table2"])
