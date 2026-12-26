"""Один автономный контейнер на один снимок. Вход только через stdin, без bind mounts."""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid


IMAGE = "sha256:4e6b70dd6cbfc88c8157ba19aa3d9f9cce6ba4703576d55459e45efcbc9c5f5d"
ENGINE = "npipe:////./pipe/dockerDesktopLinuxEngine" if os.name == "nt" else "unix:///var/run/docker.sock"
FLAGS = (
    "--pull=never", "--network=none", "--read-only", "--user=65534:65534",
    "--tmpfs=/work:rw,noexec,nosuid,nodev,size=16m,mode=1777", "--pids-limit=32",
    "--memory=192m", "--memory-swap=192m", "--cpus=1", "--cap-drop=ALL",
    "--security-opt=no-new-privileges", "--no-healthcheck", "--log-driver=none",
    "--entrypoint=/usr/bin/timeout",
)
DRIVER = Path(__file__).with_name("driver.cjs")
MAX_STREAM = 65536
MAX_TREE = 4 << 20
ISOLATION = {
    "node": "v24.15.0", "uid": 65534, "capabilities": "0000000000000000",
    "interfaces": ["lo"], "no_new_privs": "1", "seccomp": "2",
    "readonly": True, "work_tmpfs": True, "clean_env": True,
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def _run(config, payload):
    engine = ["docker", "--config", config, "--host=" + ENGINE]
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP") if k in os.environ}
    name = "iv-judge-" + uuid.uuid4().hex
    cmd = [
        *engine, "run", "--rm", "-i", "--name", name, *FLAGS, IMAGE,
        "-s", "KILL", "10", "/usr/local/bin/node", "--max-old-space-size=96",
        "-e", DRIVER.read_text(encoding="utf-8"),
    ]
    # Не накапливать произвольный stdout кандидата. Срок хоста включает задержки Docker.
    with tempfile.TemporaryFile() as stdin:
        stdin.write(payload)
        stdin.seek(0)
        with subprocess.Popen(cmd, stdin=stdin, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as proc:
            expired = threading.Event()

            def terminate():
                expired.set()
                proc.kill()

            deadline = threading.Timer(45, terminate)
            deadline.start()
            try:
                output = proc.stdout.read(MAX_STREAM + 1)
                if len(output) > MAX_STREAM:
                    proc.kill()
                proc.wait()
            finally:
                deadline.cancel()
                deadline.join()
            if len(output) > MAX_STREAM or expired.is_set():
                # Только собственное уникальное имя; --rm мог уже удалить контейнер.
                subprocess.run([*engine, "rm", "--force", name], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
            return proc.returncode, output


def observe(files, probes):
    if sum(map(len, files.values())) > MAX_TREE:
        raise ValueError("tree size")
    payload = encode({
        "files": {p: base64.b64encode(b).decode("ascii") for p, b in files.items()},
        "probes": probes,
    })
    started = time.perf_counter_ns()
    with tempfile.TemporaryDirectory(prefix="iv-empty-") as config:
        code, raw = _run(config, payload)
    result = {
        "elapsed_ns": time.perf_counter_ns() - started, "exit": code,
        "stdin_sha256": digest(payload), "stdout_stderr_sha256": digest(raw),
    }
    if code in (125, 126, 127):
        raise RuntimeError(f"Docker launch failed: {code}, {digest(raw)}")
    if code != 0 or len(raw) > MAX_STREAM:
        return result
    try:
        envelope = json.loads(raw)
    except (ValueError, RecursionError):
        return result
    if isinstance(envelope, dict) and envelope.get("isolation") == ISOLATION:
        if isinstance(envelope.get("values"), list) and len(envelope["values"]) == len(probes):
            result.update(isolation=ISOLATION, values=envelope["values"])
    return result
