"""Один автономный запуск только после явного выделения окна Docker. Без чтения профиля."""
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle import IMAGE, LIMITS, freeze
from field import HERE, OUT, encode, put, read, save, sha


def now():
    return datetime.now(timezone.utc).isoformat()


def command(arguments, body=None):
    binary = shutil.which("docker.exe")
    if not binary:
        raise RuntimeError("Docker CLI not located")
    cfg = OUT / "empty-docker"
    cfg.mkdir(exist_ok=True)
    assert not list(cfg.iterdir())
    env = dict(SystemRoot=r"C:\Windows", PATH=r"C:\Windows\System32", TEMP=str(OUT),
               TMP=str(OUT), HOME=str(OUT), USERPROFILE=str(OUT), DOCKER_CONFIG=str(cfg))
    return subprocess.run([binary, "--config", str(cfg), *arguments], cwd=OUT, env=env,
                          input=body, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def status(result):
    allowed = {"image_missing": b"No such image", "connection": b"error during connect",
               "denied": b"Access is denied", "memory": b"memory", "tmpfs": b"tmpfs",
               "permissions": b"Permission denied", "unknown_option": b"unknown flag",
               "assertion": b"AssertionError", "archive": b"tarfile", "existing_path": b"FileExistsError"}
    return dict(code=result.returncode, stderr=sha(result.stderr), stdout=sha(result.stdout),
                diagnostics=[k for k, token in allowed.items() if token in result.stderr])


def arguments(uid, payload):
    assert re.fullmatch(r"sha256:[a-f0-9]{64}", uid)
    return ["run", *LIMITS, uid, "python", "-IBS", "-X", "utf8", "-c",
            (HERE / "isolate.py").read_text(encoding="utf-8"), payload]


def main():
    if sys.argv[1:] not in (["--run"], ["--replay"]):
        raise SystemExit("Pass --run (or --replay) only with a pre-approved Docker window.")
    assert (HERE / "frozen.json").is_file()
    body, protocol = freeze()
    runs = OUT / "runs"
    runs.mkdir(exist_ok=True)
    prior = sorted(p for p in runs.iterdir() if p.is_dir())
    if bool(prior) != (sys.argv[1] == "--replay"):
        raise SystemExit("Unexpected previous-run state")
    inspect = command(["image", "inspect", "--format", "{{.Id}} {{.Os}} {{.Architecture}}", IMAGE])
    if inspect.returncode:
        print("image metadata", status(inspect))
        return 2
    uid, system, cpu = inspect.stdout.decode().split()
    assert (system, cpu) == ("linux", "amd64")
    if prior:
        assert uid == read(prior[0] / "before.json")["image_id"]
    args = arguments(uid, protocol["payload"])
    directory = runs / f"a{len(prior) + 1:03}"
    directory.mkdir()
    pre = dict(started=now(), image=IMAGE, image_id=uid, system=system, cpu=cpu,
               frozen=sha((HERE / "frozen.json").read_bytes()),
               payload=sha(body), args=sha(encode(args)), limits=LIMITS)
    save(directory / "before.json", pre)
    print("sealed", directory.name, pre["started"], uid, flush=True)
    result = command(args, body)
    receipt = dict(ended=now(), before=sha((directory / "before.json").read_bytes()), **status(result))
    put(directory / "events.jsonl", result.stdout)
    save(directory / "after.json", receipt)
    print("finished", directory.name, receipt, "rows", len(result.stdout.splitlines()), flush=True)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
