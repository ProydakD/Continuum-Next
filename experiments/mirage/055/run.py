import ast
import io
import json
import subprocess
import tarfile


def fit(points):
    for radius in range(128):
        placed = []
        prev = -1
        for p in points:
            prev = max(prev + 1, p - radius)
            if prev >= 128 or prev > p + radius:
                break
            placed.append(prev)
        else:
            return placed, radius
    return points, None


raw = subprocess.check_output(["git", "archive", "--format=tar", "3a726c1", "continuum_next"])
before = after = total = files_seen = overflow = worst = 0
with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
    for f in archive:
        if not (f.isfile() and f.name.count("/") == 1 and f.name.endswith(".py")):
            continue
        files_seen += 1
        code = archive.extractfile(f).read()
        starts = sorted(n.lineno for n in ast.walk(ast.parse(code))
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        points = [(n - 1) * 128 // len(code.splitlines()) for n in starts]
        placed, radius = fit(points)
        worst = max(worst, radius or 0)
        overflow += radius is None
        total += len(points)
        before += len(points) - len(set(points))
        after += len(placed) - len(set(placed))
print(json.dumps(dict(files=files_seen, starts=total, before=before, after=after,
                      max_shift=worst, overflow=overflow, synthetic_dense=fit([0] * 10)[1])))
