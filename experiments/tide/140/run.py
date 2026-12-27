from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

capsule = import_module("experiments.tide.140.capsule")
lab = import_module("experiments.tide.139.run")


def trial(source):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "capsule.py"
        path.write_text(source, encoding="utf8")
        result = subprocess.run([sys.executable, "-B", path.name], cwd=tmp, capture_output=True,
                                env=dict(os.environ, PYTHONPATH=str(Path.cwd())))
        return dict(exit=result.returncode, assertion=b"AssertionError" in result.stderr,
                    success=b"Ran 1 test" in result.stderr and b"OK" in result.stderr)


if __name__ == "__main__":
    batches, anchor, filters, _ = lab.incubate()
    source = Path(capsule.__file__).read_text("utf8")
    mutant = source.replace('version="v5", ', '')
    expected = list(lab.a.observe(batches, anchor, filters))
    print(json.dumps(dict(match=(batches, anchor, filters, expected) == (
        capsule.BATCHES, capsule.VERSION, capsule.FILTERS, capsule.EXPECTED),
        actions=sum(map(len, expected)),
        domain=any(word in source for word in ("prod", "staging", "calibrated", "latency", "source-")),
        standalone=trial(source), no_identity=trial(mutant))))
