"""Локальный одноразовый стенд. Недоверенный JS выполняется только внутри Docker."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path


IMAGE = "node@sha256:4e6b70dd6cbfc88c8157ba19aa3d9f9cce6ba4703576d55459e45efcbc9c5f5d"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def checked_json(path, expected=None):
    raw = path.read_bytes()
    if expected is not None and digest(raw) != expected:
        raise ValueError("integrity")
    return json.loads(raw)


def tree_hash(root):
    """Каноническая таблица файлов корпуса. Не следуем ссылкам и junction."""
    entries = []
    todo = [root]
    while todo:
        path = todo.pop()
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("link")
        if stat.S_ISDIR(info.st_mode):
            todo.extend(path.iterdir())
        elif stat.S_ISREG(info.st_mode):
            entries.append([path.relative_to(root).as_posix(), digest(path.read_bytes())])
        else:
            raise ValueError("special_file")
    return digest(canonical(sorted(entries)))


def verify_tree(root, expected):
    if tree_hash(root) != expected:
        raise ValueError("integrity")


def dependency_path(corpus, meta):
    name = meta["dependencies"]
    if name is None:
        return None
    if not re.fullmatch(r"deps/[a-zA-Z0-9_-]+/node_modules", name):
        raise ValueError("dependency_path")
    path = corpus / "private" / name
    if path.resolve() != path or digest((path.parent / "package-lock.json").read_bytes()) != meta["runner_lock_sha256"]:
        raise ValueError("lock")
    verify_tree(path, meta["dependencies_sha256"])
    return path


def _mount(path, dest):
    if "," in str(path) or '"' in str(path):
        raise ValueError("mount_path")
    return ["--mount", f"type=bind,source={path},target={dest},readonly"]


def docker_prefix(profile):
    endpoint = "npipe:////./pipe/dockerDesktopLinuxEngine" if os.name == "nt" else "unix:///var/run/docker.sock"
    return ["docker", "--config", str(profile), "--host=" + endpoint]


def command(name, tree, deps, argv):
    if argv[0] != "node":
        raise ValueError("runner")
    permissions = "--permission --allow-fs-read=/app"
    if argv == ["node", "--test"]:
        # У каждой из этих задач один тестовый файл. Не разрешаем запуск дочерних процессов.
        permissions += " --test-isolation=none"
    options = [
        "run", "--name", name, "--rm", "--interactive", "--pull=never", "--log-driver=none",
        "--network=none", "--user=1000:1000", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=64", "--memory=512m", "--cpus=1",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m", "-e", "HOME=/tmp",
        "-e", "NODE_OPTIONS=" + permissions, "-w", "/app",
    ]
    options.extend(_mount(tree, "/app"))
    if deps is not None:
        options.extend(_mount(deps, "/app/node_modules"))
    return [*docker_prefix(tree.parent / "empty-profile"), *options, IMAGE, *argv]


def _capture(cmd, stdin, record, cleanup):
    """Лимиты относятся только к локальному процессу тестов, не к обращениям к модели."""
    limit = 2 * 1024 * 1024
    pipes = [bytearray(), bytearray()]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        def drain(pipe, buf):
            while block := pipe.read(65536):
                buf.extend(block[:limit + 1 - len(buf)])
                if len(buf) > limit:
                    proc.kill()
                    break

        threads = [threading.Thread(target=drain, args=pair)
                   for pair in zip((proc.stdout, proc.stderr), pipes)]
        for thread in threads:
            thread.start()
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            code = proc.wait(timeout=90)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = None
        for thread in threads:
            thread.join()
        if any(len(buf) > limit for buf in pipes):
            record["truncated"] = True
            code = None
        if code is None:
            # Только наш одноразовый контейнер, даже если локальный клиент был прерван.
            stop = subprocess.run(cleanup, capture_output=True, timeout=20)
            record["cleanup_exit"] = stop.returncode
        return code, bytes(pipes[0]), bytes(pipes[1])


def launch(work, base, meta, deps, patch, argv, request=None):
    """Никаких путей из ответа модели, shell, репозитория, токенов или Docker socket внутри."""
    container = "vi-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(dir=work, prefix="run-") as tmp:
        tree = Path(tmp) / "tree"
        profile = Path(tmp) / "empty-profile"
        profile.mkdir()
        shutil.copytree(base, tree)
        verify_tree(tree, meta["base_sha256"])
        for path in meta["editable"]:
            if path in patch:
                (tree / path).write_bytes(patch[path].encode())
        if deps is not None:
            (tree / "node_modules").mkdir(exist_ok=True)
        cmd = command(container, tree, deps, argv)
        stdin = b"" if request is None else canonical(request)
        record = {"argv": cmd, "stdin_sha256": digest(stdin), "tree_sha256": tree_hash(tree)}
        start = time.monotonic()
        code, out, err = _capture(cmd, stdin, record, [*docker_prefix(profile), "rm", "-f", container])
        record.update(exit_code=code, stdout=out.decode(errors="replace"), stderr=err.decode(errors="replace"),
                      elapsed_s=time.monotonic() - start, stdout_sha256=digest(out), stderr_sha256=digest(err))
        verify_tree(tree, record["tree_sha256"])
        return record
