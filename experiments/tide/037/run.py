import json
import runpy
from pathlib import Path

trace = runpy.run_path(str(Path(__file__).parents[1] / "036/run.py"))["trace"]

counts = dict(n=0, equal_fp=0, equal_fn=0, twin_fp=0, twin_fn=0)
for original, twin, is_sha in [
    ("v1", "v2", False), ("a" * 40, "c" * 40, True),
    ("b" * 40, "c" * 40, True), ("B" * 40, "C" * 40, True)
]:
    for project in (None, original, "other"):
        task, source = trace("git", original, project)
        changed, second = trace("git", twin, project)
        expected = is_sha and project is None
        counts["n"] += 1
        for model, guess in [("equal", task.lower() == source.lower()),
                             ("twin", task != changed and source != second)]:
            if expected != guess:
                counts[model + ("_fp" if guess else "_fn")] += 1
print(json.dumps(counts))
