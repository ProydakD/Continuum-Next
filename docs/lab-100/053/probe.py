import json
from pathlib import Path
import subprocess
import tempfile

from continuum_next.watch import Watch

with tempfile.TemporaryDirectory() as scratch:
    root = Path(scratch)

    def git(*args):
        return subprocess.check_output(["git", "-C", scratch, *args], text=True).strip()

    git("init", "-q")
    names = ["[x].txt", "x.txt"]
    for name in names:
        (root / name).write_bytes(name.encode())
    git("add", ".")
    git("-c", "user.name=Lab", "-c", "user.email=lab@example.invalid", "commit", "-qm", "test")
    manifest = root / "watch.json"
    manifest.write_text(json.dumps(dict(workspace="lab", sources=[
        dict(kind="git", path=name, source=name, conditions="local") for name in names + ["[z].txt"]
    ])), encoding="utf-8")
    (root / names[0]).write_bytes(b"dirty")
    first, other, missing = Watch(manifest).observe()
    for signal in (first, other):
        print(signal["source"], signal["observed"]["version"] == git("rev-parse", "HEAD:" + signal["source"]))
    print("different", first["observed"] != other["observed"], missing["state"])
