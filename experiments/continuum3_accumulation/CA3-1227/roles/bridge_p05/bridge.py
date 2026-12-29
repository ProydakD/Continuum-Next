"""Read-only ESLint bridge: Python 3.12 stdlib; all JavaScript runs in offline Docker."""
from hashlib import sha256
from pathlib import Path
import io
import json
import re
import subprocess
import tarfile
import zipfile

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
OUT = LAB / "private/bridge_p05"
BASE = LAB / "private/field_p05"
FIELD = LAB / "roles/field_p05"
IMAGE = "node@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202"
CHECK_SHA = "ba784edf263c563e350be3eb8911513d244cba8952f57fa0a7ad9a11082f01f8"
RUNNER_SHA = "1485016f278aa312df00546b231fe1eeb0f5b3b330a1408cd39714afd96efac6"
FLAGS = ("--rm", "-i", "--network", "none", "--read-only", "--cap-drop", "ALL",
         "--security-opt", "no-new-privileges", "--pids-limit", "128", "--user", "65534:65534",
         "--memory", "768m", "--memory-swap", "768m", "--cpus", "1.25", "--tmpfs",
         "/tmp:rw,noexec,nosuid,nodev,size=320m,mode=1777", "--pull", "never")
BOOT = 'cd /tmp; tar xf -; tar xzf runtime.tgz; rm runtime.tgz; exec node run.cjs "$1"'
HINTS = (
    "ESLint: rules are in lib/rules and historical tests in tests/lib/rules. "
    "public(extra='') runs a smoke test. For a custom CommonJS check, try "
    "extra='assert.equal(lint(\"no-debugger\", \"debugger;\").length, 1)'. "
    "Available: assert (node:assert/strict), lint(rule, code, options=[], "
    "settings={}) returning diagnostics (settings: module, env, parserOptions), "
    "testRule(name) for an archived rule suite where its dependencies are installed. "
    "Use console.log for output. No network or installs."
)
TASK_SUFFIX = ("\n\nWork in this ESLint revision. Change only production JavaScript in lib/. "
               "Preserve behavior outside the reported case. Do not edit tests.")
SAFE = re.compile(r"(?:[a-zA-Z0-9_-][a-zA-Z0-9._-]*/)*[a-zA-Z0-9_-][a-zA-Z0-9._-]*")


class InfrastructureError(RuntimeError):
    """Missing or inconsistent field materials, or no usable container."""


class CandidateError(ValueError):
    """Invalid proposal or candidate execution failure."""


def _sha(body):
    return sha256(body).hexdigest()


def _encode(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                       separators=(",", ":")) + "\n").encode()


def _need(condition, reason):
    if not condition:
        raise InfrastructureError(reason)


def _read(path, digest=None):
    try:
        body = path.read_bytes()
    except OSError as exc:
        raise InfrastructureError("missing bridge material") from exc
    _need(digest is None or _sha(body) == digest, "field checksum mismatch")
    return body


def _load():
    lock = json.loads(_read(HERE / "lock.json"))
    _need(re.fullmatch("[a-z0-9-]+", lock["release"]), "bad release")
    folder = OUT / lock["release"]
    index = json.loads(_read(folder / "index.json", lock["index"]))
    return folder, index


_FOLDER, _INDEX = _load()


def keys() -> list[str]:
    return sorted(_INDEX["cards"], key=lambda k: _INDEX["cards"][k]["index"])


def _card(key):
    if not isinstance(key, str):
        raise KeyError("invalid ESLint card")
    post = key.startswith("after:")
    card = _INDEX["cards"][key.removeprefix("after:")]
    rev = card["next_rev" if post else "pre_rev"]
    return card, rev, _INDEX["snapshots"][rev]


def _snapshot(key, *, names_only=False):
    _, rev, spec = _card(key)
    try:
        with zipfile.ZipFile(_FOLDER / "bundle.zip") as archive:
            manifest = archive.read(rev)
            _need(_sha(manifest) == spec["sha"], "snapshot index mismatch")
            listing = json.loads(manifest)
            _need(len(listing) == spec["count"] and all(SAFE.fullmatch(p) for p in listing),
                  "invalid snapshot")
            if names_only:
                return listing
            sources = {}
            for name, digest in listing.items():
                body = archive.read(digest)
                _need(_sha(body) == digest, "visible file mismatch")
                sources[name] = body
            return sources
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise InfrastructureError("snapshot unavailable") from exc


def visible(key: str) -> dict[str, bytes]:
    return _snapshot(key)


def _allowed(sources):
    return sorted(p for p in sources if p.startswith("lib/") and p.endswith((".js", ".cjs")))


def _judge_digest(card):
    return _sha(_encode(dict(field=card["field_judge"], runs=card["runs"],
                             snapshot=_INDEX["snapshots"][card["pre_rev"]]["sha"],
                             bridge=_sha(_read(HERE / "bridge.py")), runner=RUNNER_SHA,
                             docker=FLAGS, boot=BOOT, image=IMAGE)))


def describe(key: str) -> dict:
    card, rev, _ = _card(key)
    return dict(task=card["title"] + TASK_SUFFIX, hints=HINTS,
                allowed=_allowed(_snapshot(key, names_only=True)), judge=_judge_digest(card),
                origin="https://github.com/eslint/eslint/issues/" + str(card["issue"]),
                pre_rev=rev, next_rev=card["next_rev"], license="MIT",
                environment=f"{IMAGE}; offline; runtime-sha256:{card['runtime']}")


def _apply(key, edits):
    sources = visible(key)
    allowed = set(_allowed(sources))
    if not isinstance(edits, dict) or not edits.keys() <= allowed:
        raise CandidateError("edit only displayed production JavaScript in lib/")
    for body in edits.values():
        if not isinstance(body, bytes) or b"\0" in body:
            raise CandidateError("expected UTF-8 bytes for each edit")
        try:
            body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CandidateError("invalid UTF-8") from exc
    if sum(map(len, edits.values())) > 4 * 1024 * 1024:
        raise CandidateError("edits too large")
    sources.update(edits)
    return sources


def _archive(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for name, body in files.items():
            _need(SAFE.fullmatch(name), "bad archive path")
            meta = tarfile.TarInfo(name)
            meta.mode = 0o444
            meta.size = len(body)
            tar.addfile(meta, io.BytesIO(body))
    return stream.getvalue()


def _execute(card, files, evaluator=None):
    _need(card["image"] == IMAGE, "wrong Node image")
    job = {f"work/{p}": data for p, data in files.items()}
    job["runtime.tgz"] = _read(BASE / "runtimes" / (card["flavor"] + ".tgz"), card["runtime"])
    job["run.cjs"] = _read(HERE / "run.cjs", RUNNER_SHA)
    if evaluator is None:
        job["work/check.cjs"] = _read(HERE / "check.cjs", CHECK_SHA)
    else:
        job["judge.cjs"] = evaluator
    cmd = ["docker", "run", *FLAGS, IMAGE, "timeout", "-k", "2", "80",
           "sh", "-ec", BOOT, "bridge", "check" if evaluator is None else "judge"]
    env = dict(SystemRoot=r"C:\Windows",
               PATH=r"C:\Windows\System32;C:\Program Files\Docker\Docker\resources\bin",
               HOME=str(OUT), USERPROFILE=str(OUT), TMP=str(OUT), TEMP=str(OUT))
    try:
        run = subprocess.run(cmd, input=_archive(job), capture_output=True, timeout=130, cwd=OUT, env=env)
        _need(run.returncode == 0, f"offline container failed ({run.returncode})")
        result = json.loads(run.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise InfrastructureError("offline execution unavailable") from exc
    _need(result["code"] in (None, "ETIMEDOUT", "ENOBUFS"), "cannot start Node")
    if result["code"]:
        raise CandidateError("execution limit: " + result["code"])
    if result["status"] != 0:
        if evaluator is not None:
            raise CandidateError("check terminated")
        raise CandidateError(_clean(result["out"] + "\n" + result["err"]) or "check terminated")
    return result["out"], result["err"]


def _clean(text):
    if len(text) > 16000:
        text = text[:8000] + "\n[truncated]\n" + text[-8000:]
    text = re.sub(r"\x1b\[[0-9;]*m|[\x00-\x08\x0b-\x1f\x7f]", "", text)
    if "@" in text:
        text = re.sub(r"[\w.%+-]{1,128}@[\w.-]{1,255}\.[a-zA-Z]{2,}", "[contact]", text)
    text = text.replace("/tmp/work/", "./").replace("/tmp/node_modules/", "node_modules/")
    if len(text) > 4000:
        text = text[:2100] + "\n[truncated]\n" + text[-1850:]
    return text.strip()


def public(key: str, edits: dict[str, bytes], extra: str = "") -> dict:
    card, _, _ = _card(key)
    try:
        if not isinstance(extra, str) or len(extra) > 8192 or len(extra.encode()) > 8192:
            raise CandidateError("extra must be at most 8192 UTF-8 bytes")
        files = _apply(key, edits)
        files["check.json"] = _encode(dict(major=card["major"], extra=bool(extra)))
        if extra:
            files["extra.cjs"] = extra.encode()
        out, err = _execute(card, files)
        marker = "\nCHECK:ok\n"
        if out.count(marker) != 1:
            raise CandidateError("check did not complete")
        return {"ok": True, "output": _clean(out.replace(marker, "") + "\n" + err) or "OK"}
    except UnicodeEncodeError:
        return {"ok": False, "output": "extra must be UTF-8"}
    except CandidateError as exc:
        return {"ok": False, "output": str(exc)}


def verify_cases(key: str, edits: dict[str, bytes], cases: list[dict]) -> list[list[dict]]:
    """Closed probe helper. Not exposed to participants."""
    card, _, _ = _card(key)
    source = _apply(key, edits)
    payload = _encode(dict(major=card["major"], cases=cases))
    _need(isinstance(cases, list) and 0 < len(cases) and len(payload) <= 1024 * 1024,
          "invalid case batch")
    source["check.json"] = payload
    output, _ = _execute(card, source)
    return _parse(output, "CHECK:", len(cases))


def _parse(output, prefix, count):
    lines = [line[len(prefix):] for line in output.split("\n") if line.startswith(prefix)]
    if len(lines) == 1:
        try:
            answer = json.loads(lines[0])
            if prefix == "CHECK:" and isinstance(answer, list) and len(answer) == count:
                if all(isinstance(case, list) and all(isinstance(d, dict) for d in case) for case in answer):
                    return answer
            if prefix == "RESULT:" and isinstance(answer, dict):
                return answer
        except ValueError:
            pass
    raise CandidateError("missing or incomplete check result")


def judge(key: str, edits: dict[str, bytes]) -> dict:
    if key.startswith("after:"):
        raise ValueError("use a new probe judge on an after-state")
    card, _, _ = _card(key)
    path = BASE / card["meta"]
    check = json.loads(_read(path, card["meta_sha"]))["check"]
    _need(_sha(_encode(check)) == card["field_judge"], "judge mismatch")
    harness = card["harness"]
    evaluator = _read(FIELD / harness, check["harness"][harness])
    job = check["admission"]
    suite = _read(path.parent / "hidden" / job["suite"], check["suite_sha"])
    try:
        files = _apply(key, edits)
        files[job["suite"]] = suite
        files["input.json"] = _encode(job)
        raw, _ = _execute(card, files, evaluator)
        result = _parse(raw, "RESULT:", len(job["vectors"]))
    except CandidateError:
        _need(bool(edits), "incomplete baseline execution")
        return {"success": 0, "reason": "proposal_failed", "evidence": {}}
    tests = result.get("suite", {})
    targets = result.get("contract", [])
    complete = (isinstance(tests, dict) and isinstance(targets, list)
                and tests.get("run") == card["runs"] and len(targets) == len(job["vectors"])
                and type(tests.get("failed")) is int and 0 <= tests["failed"] <= card["runs"]
                and all(isinstance(x, dict) and type(x.get("pass")) is bool for x in targets)
                and "error" not in result and "infrastructure" not in result)
    _need(bool(edits) or complete, "incomplete baseline judgment")
    passed = complete and tests.get("failed") == 0 and all(x["pass"] for x in targets)
    reason = "accepted" if passed else ("behavior" if complete else "incomplete")
    evidence = {"check_sha256": _sha(_encode(result)), "complete": complete}
    if complete:
        evidence.update(runs=card["runs"], vectors=len(targets),
                        contract_passed=sum(x["pass"] for x in targets), failures=tests["failed"])
    return {"success": int(passed), "reason": reason, "evidence": evidence}
