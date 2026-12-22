"""Сверить установленный пакет с исходниками и wheel. Запускать из отдельного venv с -I."""
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
from zipfile import ZipFile

import continuum_next

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def modules(path):
    return {f.name: sha256(f.read_bytes()).hexdigest() for f in path.glob("*.py")}


def check(wheel: Path):
    installed = Path(continuum_next.__file__).resolve().parent
    require(sys.flags.isolated and sys.prefix != sys.base_prefix, "use python -I in a separate venv")
    require(installed.is_relative_to(Path(sys.prefix).resolve()), "import outside test environment")
    expected = modules(ROOT / "continuum_next")
    with ZipFile(wheel) as package:
        archive = {name.split("/", 1)[1]: sha256(package.read(name)).hexdigest()
                   for name in package.namelist() if name.startswith("continuum_next/") and name.endswith(".py")}
    require(archive == expected == modules(installed), "source, package and installation disagree")
    release = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    require(version("continuum-next") == continuum_next.__version__ == release, "wrong metadata")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        project = root / "example"
        project.mkdir()
        (project / "pyproject.toml").write_text("[tool.example]\n", encoding="utf-8")

        def cli(*args):
            command = [sys.executable, "-I", "-B", "-X", "utf8", "-m", "continuum_next", "--auto", "--home",
                       str(root / "profile"), "--actor", "wheel", "--json", *map(str, args)]
            return json.loads(subprocess.check_output(command, cwd=project, timeout=30))

        require(cli("status")["events"] == 0 and not (root / "profile").exists(), "unexpected initialization")
        task = cli("new", "Quantity", "--objective", "Verify", "--next", "Claim")["id"]
        cli("claim", task, "--rev", "1")
        require(cli("list", "--lease", "mine")["tasks"][0]["id"] == task, "lease")
        path = root / "trial.jsonl"
        report = cli("export-history", task, path)
        cli("save", task, "--rev", "2", "--next", "Check", "--result", "reported")
        require(cli("list", "--lease", "available")["tasks"][0]["id"] == task, "released task")
        verified = cli("check-history", task, path, "--at", "2")
        require(report["sha256"] == verified["sha256"] == sha256(path.read_bytes()).hexdigest(), "history")
        before = cli("audit")
        require(cli("reindex", "--staged")["tasks"] == 1, "staged index")
        require(before == cli("audit") and cli("status")["index_ready"], "index replay")
        require(before["events"] == 3, "unexpected journal size")
    return dict(client=release, modules=len(expected), events=before["events"], history_revision=verified["revision"],
                wheel_sha256=sha256(wheel.read_bytes()).hexdigest(), staged=True)


if __name__ == "__main__":
    print(json.dumps(check(Path(sys.argv[1]))))
