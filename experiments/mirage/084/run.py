import json
import subprocess


def read(path):
    return subprocess.check_output(["git", "show", "3a726c1:" + path]).decode("utf8")

from pathlib import Path
from tempfile import TemporaryDirectory


items = json.loads(read("examples/initial.json")) + json.loads(read("examples/suggestions-receipt.json"))[:1]
claims = [c for c in items if c["kind"] == "claim"]
challenged = {e["claim"] for e in json.loads(read("examples/challenge.json"))
              if e["stance"] == "contradicts"}
for _ in claims:
    challenged.update(c["id"] for c in claims if challenged.intersection(c.get("requires", [])))


def page(review=None, target=None, addition=False):
    lines = []
    for c in claims:
        title = c["text"]
        if review == "inline" and c["id"] in challenged:
            title += " [пересмотреть]"
        if target == c["id"]:
            title += ("\n" if addition else " ") + "Принято."
        lines.extend(["## " + c["id"], "", title, "", "---", ""])
    if review == "footer":
        lines.append("Пересмотреть: " + ", ".join(sorted(challenged)))
    return ("\n".join(lines) + "\n").encode()


results = {}
with TemporaryDirectory(dir=".") as scratch:
    root = Path(scratch)
    (root / "base").write_bytes(page())
    for placement in ("footer", "inline"):
        (root / "review").write_bytes(page(placement))
        for mode in ("edit", "insert"):
            conflicts = []
            for claim in claims:
                key = claim["id"]
                (root / "human").write_bytes(page(target=key, addition=mode == "insert"))
                trial = subprocess.run(["git", "merge-file", "-p", "human", "base", "review"],
                                       cwd=root, capture_output=True)
                if trial.returncode not in (0, 1):
                    raise RuntimeError(trial.stderr)
                if trial.returncode:
                    conflicts.append(key)
            results[placement + "_" + mode] = conflicts
print(json.dumps(dict(expected=sorted(challenged), observed=results, trials_per_mode=len(claims))))
