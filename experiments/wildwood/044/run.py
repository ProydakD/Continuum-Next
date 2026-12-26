import io
import json
import subprocess
import sys
import tempfile
import zipfile


def run_probe(commit, program, *paths):
    raw = subprocess.check_output(["git", "archive", "--format=zip", commit, "continuum_next", *paths])
    with tempfile.TemporaryDirectory() as work:
        with zipfile.ZipFile(io.BytesIO(raw)) as snapshot:
            snapshot.extractall(work)
        # Только код фиксированной ревизии и stdlib; не брать локальный checkout через PYTHONPATH.
        probe = "import sys; sys.path.insert(0, '.'); " + program
        result = subprocess.check_output([sys.executable, "-IBS", "-c", probe], cwd=work)
        return json.loads(result.decode("ascii"))


def summary(number):
    return json.loads(subprocess.check_output([
        "git", "show", f"0902c09c4b873480580abc799efac0142d603a1c:artifacts/suggestions-{number}/summary.json"]))


def matches(record, old):
    assert record["fixture_sha256"] == old["fixture_sha256"]
    return [all(row[k] == prior[k] for k in ("topic", "labels", "warnings", "errors"))
            for row, prior in zip(record["trials"], old["trials"], strict=True)]


legacy, previous, following = map(summary, (23, 24, 25))
joint = "6b84de25bb92531477651d9e277da05ca2185816"
parents = subprocess.check_output(["git", "show", "-s", "--format=%P", joint]).decode().split()
observations = {}
for commit in parents + [joint]:
    record = run_probe(commit, "import json; from tools.benchmark_suggestions import run; print(json.dumps(run()))",
                       "tools/benchmark_suggestions.py", "examples/suggestions-benchmark.json")
    drift = [name for name in ("suggestions_sha256", "node_junit_sha256", "receipts_sha256")
             if record[name] != previous[name]]
    hits = matches(record, previous)
    observations[commit[:7]] = dict(drift=drift, repeat=sum(hits), cases=len(hits),
                                   file_gate=0 if drift else len(hits),
                                   against_25=sum(matches(record, following)),
                                   withdrawn_23=[n for n, ok in enumerate(matches(record, legacy)) if not ok])
print(json.dumps(observations))
