"""Read-only мост p02. Хост читает только проверенные байты, исполнение — в offline Docker."""
from functools import lru_cache
from io import BytesIO
import json
import re
import subprocess
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from p02_io import DOCKER, HERE, IMAGE, PRIVATE, SOURCE, TEST, InfrastructureError, encode, read, sha

HINTS = (
    "Use the historical src/sqlfluff package. Python 3.13 offline; no SQL server. "
    "test/api contains historical examples, not the full suite. "
    "An empty extra runs an ANSI parse smoke. Example extra (Python):\n"
    "from sqlfluff.core import Linter\n"
    "result = Linter(dialect='ansi').parse_string('SELECT 1')\n"
    "assert not (result.violations if hasattr(result, 'violations') else result[1])"
)


@lru_cache(maxsize=1)
def _catalog():
    try:
        version = (HERE / "CURRENT").read_text("ascii").strip()
        if not re.fullmatch("[0-9a-f]{64}", version):
            raise InfrastructureError("Invalid snapshot identifier")
        raw = (PRIVATE / "manifests" / (version + ".json")).read_bytes()
        if sha(raw) != version:
            raise InfrastructureError("Bridge manifest checksum mismatch")
        index = json.loads(raw)
        for filename, digest in index["runtime"].items():
            if sha((HERE / filename).read_bytes()) != digest:
                raise InfrastructureError("Bridge implementation differs from snapshot")
        return index
    except (OSError, ValueError, KeyError) as exc:
        raise InfrastructureError("Unavailable bridge manifest") from exc


def keys() -> list[str]:
    catalog = _catalog()["cards"]
    return sorted(catalog, key=lambda k: catalog[k]["index"])


def _card(key):
    name = key.removeprefix("after:")
    record = _catalog()["cards"][name]
    state = record["post" if key != name else "pre"]
    return record, json.loads(read(state))


def _writable(path):
    return SOURCE.fullmatch(path) and not path.endswith("/py.typed")


def describe(key: str) -> dict:
    record, state = _card(key)
    task = read(record["task"]).decode("utf8")
    return dict(
        task=task, hints=HINTS, allowed=sorted(p for p in state["files"] if _writable(p)),
        judge=record["judge"], origin=record["origin"], pre_rev=state["rev"],
        next_rev=record["next_rev"], license="MIT", environment=state["environment"],
    )


def visible(key: str) -> dict[str, bytes]:
    _, state = _card(key)
    return _source(state)


def _source(state):
    result = {}
    for path, digest in state["files"].items():
        if not (SOURCE.fullmatch(path) or TEST.fullmatch(path)):
            raise InfrastructureError("Unexpected path in snapshot")
        result[path] = read(digest)
    return result


class _InvalidInput(ValueError):
    pass


def _validate(state, edits):
    if not isinstance(edits, dict):
        raise _InvalidInput("edits must map relative paths to complete UTF-8 bytes")
    size = 0
    for path, raw in edits.items():
        if not isinstance(path, str) or path not in state["files"] or not _writable(path):
            raise _InvalidInput("Only existing, editable src/sqlfluff files may change")
        if not isinstance(raw, bytes) or len(raw) > 1_000_000 or b"\0" in raw:
            raise _InvalidInput("Expected a text file of at most 1,000,000 bytes")
        try:
            raw.decode("utf8")
        except UnicodeDecodeError as exc:
            raise _InvalidInput("File is not UTF-8") from exc
        size += len(raw)
    if size > 8 * 1024 * 1024:
        raise _InvalidInput("Combined replacement files exceed 8 MiB")


def _pack(state, edits, scripts):
    # В пакет не попадают карточка, Git, ответ, другие срезы и пути хоста.
    packet = BytesIO()
    with ZipFile(packet, "w") as archive:
        for name, digest in state["wheels"].items():
            archive.writestr(name, read(digest))
        for path, raw in (_source(state) | edits).items():
            archive.writestr("case/" + path, raw, compress_type=ZIP_DEFLATED, compresslevel=1)
        dist = "case/src/sqlfluff-0.0.0.dist-info/"
        archive.writestr(dist + "METADATA", "Metadata-Version: 2.1\nName: sqlfluff\nVersion: 0.0.0\n")
        archive.writestr(dist + "entry_points.txt", state["entries"])
        for path, raw in scripts.items():
            archive.writestr(path, raw)
    return packet.getvalue()


def _run(packet):
    name = "bridge-p02-" + uuid4().hex
    script = read(_catalog()["capsule"]).decode("utf8")
    cmd = [*DOCKER, "--name", name, IMAGE, "python", "-I", "-B", "-c", script]
    try:
        result = subprocess.run(cmd, input=packet, capture_output=True, timeout=100)
    except subprocess.TimeoutExpired as exc:
        subprocess.run(["docker", "rm", "--force", name], capture_output=True, timeout=15)
        raise InfrastructureError("Container deadline exceeded") from exc
    except OSError as exc:
        raise InfrastructureError("Docker unavailable") from exc
    if result.returncode:
        raise InfrastructureError(f"Docker or bootstrap failed: exit {result.returncode}, stderr={sha(result.stderr)}")
    try:
        rows = json.loads(result.stdout)
        if not isinstance(rows, list) or not all(isinstance(r, dict) and "status" in r for r in rows):
            raise ValueError
        return rows
    except (ValueError, RecursionError) as exc:
        raise InfrastructureError("No verifiable container report") from exc


def _clean(text):
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = "".join(c for c in text if c.isprintable() or c in "\t\n")
    return text.replace("/tmp/case/", "").replace("/tmp/deps/", "deps/").strip()[:4096]


def _test(key, edits, extra, limit):
    _, state = _card(key)
    try:
        _validate(state, edits)
        if not isinstance(extra, str) or len(extra.encode("utf8")) > limit:
            raise _InvalidInput(f"Expected Python text at most {limit} bytes")
        if not extra.strip():
            raise _InvalidInput("Expected a non-empty test")
    except (_InvalidInput, UnicodeEncodeError) as exc:
        return {"ok": False, "output": str(exc)}
    rows = _run(_pack(state, edits, {"case/extra.py": extra}))
    if len(rows) != 1 or rows[0]["status"] not in ("test", "timeout"):
        raise InfrastructureError("Unexpected public run report")
    row = rows[0]
    if row["status"] == "timeout":
        return {"ok": False, "output": "Python test timed out after 16s"}
    output = _clean(row["output"])
    return {"ok": row["exit"] == 0, "output": output or f"Python test exited {row['exit']}"}


def public(key: str, edits: dict[str, bytes], extra: str = "") -> dict:
    if isinstance(extra, str) and not extra.strip() and len(extra.encode("utf8")) <= 8192:
        extra = "import sys\nsys.argv=['smoke.py', 'ansi']\n" + read(_catalog()["smoke"]).decode("utf8")
    return _test(key, edits, extra, 8192)


def check(key: str, edits: dict[str, bytes], test: str) -> dict:
    """Изолированная проверка авторов probes, не дополнительное средство исполнителя."""
    return _test(key, edits, test, 131072)


def judge(key: str, edits: dict[str, bytes]) -> dict:
    if key.startswith("after:"):
        raise KeyError("Post-state is only a base for probes")
    record, state = _card(key)
    package = json.loads(read(record["judge"]))
    if (package["pre"] != record["pre"] or package["runtime"] != _catalog()["runtime"]
            or package["docker"] != DOCKER or package["image"] != IMAGE):
        raise InfrastructureError("Oracle configuration does not match the snapshot")
    oracle = json.loads(read(package["oracle"]))
    scripts = {"judge.py": read(oracle["code"]), "case/spec.json": encode(oracle["checks"])}
    try:
        _validate(state, edits)
    except _InvalidInput:
        return {"success": 0, "reason": "invalid_edits", "evidence": {"attempts": 0}}
    count = len(oracle["checks"]["positive"])
    rows = _run(_pack(state, edits, scripts))

    def complete(trials):
        return len(trials) == 3 and all(
            r["status"] == "assessed" and len(r["checks"]) == count for r in trials
        )

    if not complete(rows):
        if not edits or not complete(_run(_pack(state, {}, scripts))):
            raise InfrastructureError("Oracle failed on the unmodified snapshot")
        return {"success": 0, "reason": "candidate_error",
                "evidence": {"attempts": len(rows), "statuses": [r["status"] for r in rows]}}
    matches = [r["checks"].count("ok") for r in rows]
    stable = rows[0] == rows[1] == rows[2]
    passed = stable and matches[0] == count
    return {"success": int(passed), "reason": "pass" if passed else "mismatch" if stable else "unstable",
            "evidence": {"attempts": 3, "checks": count, "passed": matches, "stable": stable}}
