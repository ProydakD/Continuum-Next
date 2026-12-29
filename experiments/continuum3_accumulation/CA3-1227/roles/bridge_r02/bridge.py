"""Read-only, offline Prettier card adapter. Only setup and verification use Git."""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import uuid

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
VAULT = LAB / "private" / "bridge_r02"
FIELD = LAB / "private" / "field_r02"
TOOLS = HERE.parent / "field_r02"
IMAGE = "sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202"
FLAGS = [
    "--pull", "never", "--network", "none", "--read-only", "--cap-drop", "ALL",
    "--security-opt", "no-new-privileges", "--pids-limit", "128", "--user", "65534:65534",
    "--cpus", "1.5", "--memory", "1g", "--memory-swap", "1g",
    "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=315m,mode=1777", "-i", "--rm",
]
CLIENT = "e260be92f110043cc7eea952ab7c489832b0faf63c8390fae8ea73cfca848485"
LOADER = "0ed8fae4e57094ad91f47f0f4d357ce190951e7a16f7aa30c222d145b4ae708b"
ID = re.compile(r"r02-[0-9a-f]{16}")
DIGEST = re.compile(r"[0-9a-f]{64}")
HINTS = (
    "Edit the supplied Prettier source files, not package metadata. The public check runs "
    "an async JavaScript body with prettier, assert (node:assert/strict) and require. "
    "Use extra=\"console.log(JSON.stringify(await prettier.format('const x=1;', {parser:'flow'})));\" "
    "or leave extra empty for a smoke test. No network or dependency installation."
)


class InfrastructureError(RuntimeError):
    """No usable measurement. Do not convert to a failed solution."""


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _encode(value) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                       allow_nan=False) + "\n").encode()


def _read(path: Path, expected: str) -> bytes:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise InfrastructureError("missing local material: " + path.name) from exc
    if _sha(raw) != expected:
        raise InfrastructureError("local checksum mismatch: " + path.name)
    return raw


def _index():
    try:
        ref = (HERE / "ACTIVE").read_text("ascii").strip()
        if not DIGEST.fullmatch(ref):
            raise InfrastructureError("invalid inventory pointer")
        return json.loads(_read(VAULT / "inventory" / (ref + ".json"), ref))["cards"]
    except (OSError, ValueError, KeyError) as exc:
        raise InfrastructureError("no valid frozen inventory") from exc


def keys() -> list[str]:
    return [card["id"] for card in _index()]


def _lookup(key):
    if not isinstance(key, str) or not ID.fullmatch(key.removeprefix("after:")):
        raise KeyError("invalid card key")
    name = key.removeprefix("after:")
    for card in _index():
        if card["id"] == name:
            return card, "after" if key != name else "pre"
    raise KeyError("card not in inventory")


def _state(card, when):
    digest = card[when]
    if not DIGEST.fullmatch(digest):
        raise InfrastructureError("missing snapshot")
    raw = _read(VAULT / "states" / (digest + ".gz"), digest)
    return json.loads(gzip.decompress(raw))


def _files(state):
    return {path: text.encode("utf-8") for path, text in state["files"].items()}


def visible(key: str) -> dict[str, bytes]:
    return _files(_state(*_lookup(key)))


def _environment(state):
    return _sha(_encode([IMAGE, FLAGS, state["cwd"], state["graph"],
                         state["packages"], state["resources"]]))


def _judge_digest(card, when, environment):
    return _sha(_encode({
        "engine": _sha((HERE / "bridge.py").read_bytes()),
        "driver": _sha((HERE / "driver.cjs").read_bytes()),
        "loader": LOADER, "client": CLIENT, "snapshot": card[when],
        "environment": environment, "criteria": "all-equal-two-format-runs/repeat-3/v1",
        "acceptance": card["acceptance"] if when == "pre" else None,
    }))


def describe(key: str) -> dict:
    card, when = _lookup(key)
    state = _state(card, when)
    environment = _environment(state)
    if when == "pre":
        task = _read(VAULT / "tasks" / (card["task"] + ".txt"), card["task"]).decode()
    else:
        task = "Use this post-change Prettier snapshot only as the base for a separate task.\n"
    return {
        "task": task, "hints": HINTS,
        "allowed": [p for p in state["files"] if p != "package.json"],
        "judge": _judge_digest(card, when, environment), "origin": card["origin"],
        "pre_rev": state["revision"], "next_rev": card["next_rev"],
        "license": "MIT", "environment": "node:24.24.0-bookworm-slim offline " + environment,
    }


def _package(tag, digest):
    if not re.fullmatch(r"[a-f0-9]{24}", tag):
        raise InfrastructureError("package tag mismatch")
    path = FIELD / "runtime" / (tag + ".gz")
    if not path.is_file():
        path = FIELD / "packages" / (tag + ".gz")
    return _read(path, digest)


def _frame(raw):
    return struct.pack(">I", len(raw)) + raw


def _payload(state, edits, request):
    files = _files(state)
    if not isinstance(edits, dict):
        raise ValueError("edits must be a mapping of full files")
    for path, raw in edits.items():
        if path not in files or path == "package.json" or not isinstance(raw, bytes):
            raise ValueError("invalid edit path or type")
        if b"\0" in raw:
            raise ValueError("non-text edit")
        raw.decode("utf-8")
        files[path] = raw
    if sum(map(len, files.values())) > 16 << 20:
        raise ValueError("edited project exceeds 16 MiB")
    resources = state["resources"]
    config = dict(files={p: base64.b64encode(raw).decode() for p, raw in files.items()} | resources,
                  inputs=request["inputs"], graph=state["graph"], client=request["client"])
    frames = [_frame(gzip.compress(_encode(config), compresslevel=2, mtime=0))]
    for tag in sorted(state["graph"]["tree"]):
        frames.append(_frame(_package(tag, state["packages"][tag])))
    return b"".join(frames)


def _driver(state, public_mode, attempts):
    # Reuse the field custodian's exact path validation, unpacking and dependency graph.
    loader = _read(TOOLS / "sandbox.cjs", LOADER).decode().split("const attempts = [];")[0]
    if state["cwd"] not in ("/tmp/work", "/tmp/prettier"):
        raise InfrastructureError("unapproved runtime root")
    loader = loader.replace('"/tmp/work"', json.dumps(state["cwd"]))
    driver = (HERE / "driver.cjs").read_text(encoding="utf-8")
    return loader + f"const count = {attempts}, isPublic = {json.dumps(public_mode)};\n" + driver


def _run(state, edits, request, *, public_mode, attempts):
    if type(attempts) is not int or not 1 <= attempts <= 3:
        raise ValueError("expect 1 to 3 attempts")
    data = _payload(state, edits, request)
    config = VAULT / "docker-empty"
    if not config.is_dir() or any(config.iterdir()):
        raise InfrastructureError("empty Docker configuration directory required")
    docker = ["docker", "--config", str(config)]
    name = "r02-" + uuid.uuid4().hex
    script = _driver(state, public_mode, attempts)
    command = [*docker, "run", "--name", name, *FLAGS, IMAGE, "node", "-e", script]
    try:
        proc = subprocess.run(command, input=data, capture_output=True, timeout=85)
    except subprocess.TimeoutExpired as exc:
        # Disconnecting the CLI alone does not guarantee container termination.
        try:
            subprocess.run([*docker, "rm", "-f", name], capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as cleanup:
            raise InfrastructureError("Docker timeout; check isolated container " + name) from cleanup
        raise InfrastructureError("Docker timeout") from exc
    except OSError as exc:
        raise InfrastructureError("cannot launch Docker") from exc
    if proc.returncode:
        raise InfrastructureError(f"Docker or harness exited {proc.returncode}; stderr sha256 {_sha(proc.stderr)}")
    try:
        output = json.loads(proc.stdout)
    except (ValueError, RecursionError) as exc:
        raise InfrastructureError("invalid driver envelope") from exc
    if not isinstance(output, list) or len(output) != attempts:
        raise InfrastructureError("incomplete driver envelope")
    return output


def _clean(text):
    text = re.sub(r"\x1b\[[\d;]*[a-zA-Z]", "", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", text)
    text = re.sub(r"(?i)\b(?:https?|git|ftp)://[^\s\"'<>]+", "[link]", text)
    text = re.sub(r"[\w.+-]{1,128}@[\w.-]{1,255}\.[A-Za-z]{2,}", "[address]", text)
    text = text.replace("/tmp/prettier/", "./").replace("/tmp/work/", "./")
    text = re.sub(r"/tmp/store/[0-9a-f]{24}/", "[dependency]/", text)
    return text.encode("utf-8", "replace")[:8192].decode("utf-8", "ignore")


def public(key: str, edits: dict[str, bytes], extra: str = "") -> dict:
    if not isinstance(extra, str) or len(extra.encode()) > 8192 or "\0" in extra:
        raise ValueError("extra must be at most 8192 UTF-8 bytes")
    state = _state(*_lookup(key))
    body = extra if extra.strip() else (
        "assert.equal(await prettier.format('const x=1;', {parser:'flow'}), 'const x = 1;\\n');"
        "console.log('smoke passed');"
    )
    client = (
        '"use strict";\n(async () => {\n'
        'const assert = require("node:assert/strict");\n'
        'const prettier = require("./");\n' + body +
        '\n})().catch(err => { console.error(err); process.exitCode = 1; });\n'
    )
    result, = _run(state, edits, {"client": client, "inputs": []}, public_mode=True, attempts=1)
    return {"ok": result["ok"], "output": _clean(result["output"])}


def observe(key: str, edits: dict[str, bytes], inputs: list[dict], *, attempts: int = 1) -> list:
    """Isolated engine calls for independent probes. No expected values in the child."""
    state = _state(*_lookup(key))
    if not inputs or not all(isinstance(t["input"], str) and isinstance(t["options"], dict)
                             for t in inputs):
        raise ValueError("a nonempty list of input/options pairs is required")
    request = {
        "client": _read(TOOLS / "call.cjs", CLIENT).decode(),
        "inputs": [{"input": t["input"], "options": t["options"]} for t in inputs],
    }
    return _run(state, edits, request, public_mode=False, attempts=attempts)


def judge(key: str, edits: dict[str, bytes]) -> dict:
    card, when = _lookup(key)
    if when != "pre":
        raise ValueError("post-change states require an independent probe oracle")
    fixture = FIELD / "cases" / card["id"] / "hidden" / "tests.json"
    hidden = json.loads(_read(fixture, card["acceptance"]))
    cases = [hidden["sentinel"], *hidden["regression"], *hidden["control"]]
    expected = [_sha(t["output"].encode()) for t in cases]
    attempts = observe(key, edits, cases, attempts=3)
    evidence = {"total": len(expected), "attempts": len(attempts),
                "observations_sha256": _sha(_encode(attempts))}
    trial = attempts[0]
    if not all(other == trial for other in attempts):
        reason = "unstable"
    elif not isinstance(trial, list) or len(trial) != len(expected):
        reason = "program_error"
    else:
        failed = [i for i, (actual, digest) in enumerate(zip(trial, expected))
                  if actual != {"first": digest, "second": digest}]
        evidence["failed"] = len(failed)
        reason = "format_or_repeat_mismatch" if failed else "passed"
    if not edits and (reason != "format_or_repeat_mismatch" or
                      trial[0] != {"first": expected[0], "second": expected[0]}):
        raise InfrastructureError("pre-change baseline no longer reproduces the field control")
    return {"success": int(reason == "passed"), "reason": reason, "evidence": evidence}
