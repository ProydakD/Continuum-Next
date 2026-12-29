"""Диспетчер внутри одноразового Docker. На хосте файл не исполняется."""
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import tempfile
import zipfile


def digest(body):
    return hashlib.sha256(body).hexdigest()


def emit(**event):
    print(json.dumps(event, sort_keys=True, separators=(",", ":")), flush=True)


def safe_output(root, name, executable=False):
    p = PurePosixPath(name)
    assert not p.is_absolute() and ".." not in p.parts and "\\" not in name
    target = root.joinpath(*p.parts)
    assert target.is_relative_to(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o700 if executable else 0o600)
    return os.fdopen(fd, "wb")


def expand(plan, archive):
    # Никаких ссылок, владельцев, специальных файлов, установщиков или каталогов хоста.
    expanded = 0
    exclude = {"test", "tests", "site-packages", "idlelib", "tkinter", "ensurepip", "__pycache__"}
    for record in plan["archives"]:
        name = record["name"]
        data = archive.read("archives/" + name)
        assert digest(data) == record["sha256"] and len(data) == record["bytes"]
        if name.endswith(".tar.gz"):
            with tarfile.open(fileobj=io.BytesIO(data), mode="r|gz") as src:
                for file in src:
                    if not file.isfile():
                        continue
                    binary = file.name == "python/bin/python3.12"
                    library = file.name == "python/lib/libpython3.12.so.1.0"
                    stdlib = file.name.startswith("python/lib/python3.12/") and not (
                        exclude & set(PurePosixPath(file.name).parts))
                    if not (binary or library or stdlib):
                        continue
                    expanded += file.size
                    assert expanded < 580_000_000
                    with safe_output(Path("/tool"), file.name, executable=binary) as output:
                        with src.extractfile(file) as member:
                            for block in iter(lambda: member.read(1024 * 1024), b""):
                                output.write(block)
        else:
            assert name.endswith(".whl")
            with zipfile.ZipFile(io.BytesIO(data)) as wheel:
                for file in wheel.infolist():
                    if file.is_dir() or ".data/" in file.filename:
                        continue
                    expanded += file.file_size
                    assert expanded < 580_000_000 and not file.filename.endswith(".pth")
                    with safe_output(Path("/tool/deps"), file.filename) as output:
                        output.write(wheel.read(file))
    return expanded


def execute(archive, controller, case=None, variant=None):
    mode = "control" if case is None else case["mode"]
    with tempfile.TemporaryDirectory(dir="/tmp") as scratch:
        cwd = Path(scratch)
        def unpack(target, identity):
            body = archive.read("objects/" + identity)
            assert digest(body) == identity
            with safe_output(cwd, target) as local:
                local.write(body)
        unpack("child.py", controller)
        command = ["/tool/python/bin/python3.12", "-IBS", "-X", "utf8", "child.py", mode]
        if case is not None:
            unpack("judge.py", case["judge"])
            for p, identity in case["visible"].items():
                assert p.startswith("pandas/") and p.endswith(".py")
                unpack("src/" + p, case["variants"][variant] if p == case["target"] else identity)
            command += [case["target"], case["variants"][variant]]
        env = dict(PATH="/tool/python/bin", LD_LIBRARY_PATH="/tool/python/lib", HOME=scratch,
                   TMPDIR=scratch, LANG="C.UTF-8", TZ="UTC", OPENBLAS_NUM_THREADS="1",
                   OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1")
        try:
            proc = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        except subprocess.TimeoutExpired:
            return dict(stage="timeout")
        except OSError as error:
            return dict(stage="start_failed", errno=error.errno)
        if proc.returncode != 0:
            # Ни сообщений исключений с данными, ни вывода чужой программы в журнал не передаём.
            flags = {"missing_shared_library": b"cannot open shared object file",
                     "assert": b"AssertionError", "missing_module": b"ModuleNotFoundError",
                     "permissions": b"Permission denied", "import": b"ImportError"}
            return dict(stage="process_error", code=proc.returncode, stderr_sha256=digest(proc.stderr),
                        flags=[name for name, marker in flags.items() if marker in proc.stderr])
        try:
            result = json.loads(proc.stdout)
        except ValueError:
            return dict(stage="bad_stdout", stdout_sha256=digest(proc.stdout))
        if proc.stderr:
            result["stderr_sha256"] = digest(proc.stderr)
        return result


def main():
    assert sys.platform == "linux" and os.getuid() == os.getgid() == 65534
    assert sys.version_info[:2] == (3, 13) and sys.flags.isolated and sys.flags.no_site
    raw = sys.stdin.buffer.read(170_000_001)
    assert len(raw) <= 170_000_000 and digest(raw) == sys.argv[1]
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        plan = json.loads(archive.read("plan.json"))
        expanded = expand(plan, archive)
        control = execute(archive, plan["child"])
        emit(mode="control", expanded=expanded, outcome=control, payload=sys.argv[1])
        if control["stage"] != "environment_ok":
            return
        for case in plan["cases"]:
            for name in ("before", "reference", "wrong", "alternative"):
                if name not in case["variants"]:
                    continue
                for n in range(1, 4):
                    result = execute(archive, plan["child"], case, name)
                    emit(mode=case["mode"], case=case["case"], variant=name, repeat=n, outcome=result)


if __name__ == "__main__":
    main()
