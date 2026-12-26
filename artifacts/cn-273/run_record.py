"""Записать команду вместе с двумя исходными потоками и статусом."""
from datetime import datetime, UTC
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys


def run(path, argv, cwd=None, env=None):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    argv = list(map(str, argv))
    start = datetime.now(UTC)
    result = subprocess.run(argv, capture_output=True, cwd=cwd, env=env)
    end = datetime.now(UTC)
    record = dict(argv=argv, cwd=str(cwd or Path.cwd()), start=start.isoformat(), end=end.isoformat(),
                  exit=result.returncode)
    for name in ("stdout", "stderr"):
        payload = getattr(result, name)
        Path(f"{path}.{name}").write_bytes(payload)
        record[name] = hashlib.sha256(payload).hexdigest()
    Path(f"{path}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8", newline="\n")
    print(path.name, result.returncode, flush=True)
    return result


if __name__ == "__main__":
    result = run(sys.argv[1], [sys.executable, "-B", "-X", "utf8", *sys.argv[2:]],
                 env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    print((result.stderr or result.stdout)[-500:].decode("utf-8", "replace"))
    sys.exit(result.returncode)
