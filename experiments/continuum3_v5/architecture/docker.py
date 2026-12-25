"""Одноразовый Linux Docker без сети, томов и путей хоста. Разрешённый перечень файлов."""

import argparse
from hashlib import sha256
import io
from pathlib import Path
import subprocess
import tarfile
import zipfile

from .run import write_json

IMAGE = "python@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7"


def stage(args):
    files = {}
    packages = dict(architecture=Path(__file__).parent, memory=args.memory, sql=args.sql)
    for name, folder in packages.items():
        for path in folder.glob("*.py"):
            if not path.is_symlink() and path.is_file():
                files[name + "/" + path.name] = path.read_bytes()
        if name + "/__init__.py" not in files:
            raise ValueError(f"missing package {folder}")
    with zipfile.ZipFile(args.wheel) as wheel:
        for path in wheel.namelist():
            if path.startswith("continuum_next/") and ".." not in path and not path.endswith("/"):
                files[path] = wheel.read(path)
    if "continuum_next/__init__.py" not in files:
        raise ValueError("invalid wheel")
    if args.command[0] == "calibrate":
        for size in (128, 512, 4096):
            name = f"dev-{size}.jsonl"
            files["panels/" + name] = (args.panels / name).read_bytes()
    if args.command[0] == "execute":
        for name in ("manifest.json", "projects.jsonl", "roster.json", "pairs.json"):
            files["panels/" + name] = (args.panels / name).read_bytes()
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for name, data in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    return archive.getvalue(), {name: sha256(data).hexdigest() for name, data in files.items()}


def docker(*args, **kw):
    return subprocess.run(["docker", *args], check=True, **kw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sql", type=Path, default=Path(__file__).parent.parent / "sql")
    parser.add_argument("--memory", type=Path, default=Path(__file__).parent.parent / "memory")
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--panels", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    blob, manifest = stage(args)
    command = ["python", "-B", "-X", "utf8", "-m", "architecture", *args.command]
    write_json(out / "inputs.json", dict(image=IMAGE, command=command, files=manifest,
                                        wheel_sha256=sha256(args.wheel.read_bytes()).hexdigest()))
    cid = docker("create", "--pull=never", "--network", "none", "--workdir", "/bench",
                 "-e", "PYTHONHASHSEED=272", IMAGE, *command, capture_output=True).stdout.decode().strip()
    try:
        docker("cp", "-", cid + ":/bench", input=blob)
        with (out / "stdout.txt").open("xb") as stdout, (out / "stderr.txt").open("xb") as stderr:
            run = subprocess.run(["docker", "start", "-a", cid], stdout=stdout, stderr=stderr)
        status = int(docker("inspect", "-f", "{{.State.ExitCode}}", cid, capture_output=True).stdout)
        write_json(out / "exit.json", dict(client=run.returncode, container=status))
        print((out / "stdout.txt").read_text(encoding="utf-8"))
        print((out / "stderr.txt").read_text(encoding="utf-8"))
        docker("cp", cid + ":/bench/out/.", str(out))
        if status or run.returncode:
            raise SystemExit(status or run.returncode)
    finally:
        docker("rm", "-f", cid, capture_output=True)


if __name__ == "__main__":
    main()
