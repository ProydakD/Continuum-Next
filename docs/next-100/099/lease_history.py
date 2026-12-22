"""Опыт 025. Из распаковки 2.3.1 создаёт только НОВЫЙ синтетический журнал."""
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from continuum_next import Store, __version__


def main(path: Path):
    if __version__ != "2.3.1" or path.exists() or path.is_symlink():
        raise ValueError("use a 2.3.1 checkout and a fresh destination")
    owner = Store(path, actor="a")
    with patch("continuum_next.store.time.time", return_value=100):
        key = owner.create_task("lease", "compare", "check")["id"]
        owner.claim_task(key, expected_revision=1, lease_seconds=7200)
    with patch("continuum_next.store.time.time", return_value=110):
        owner.claim_task(key, expected_revision=2, lease_seconds=30)
    with patch("continuum_next.store.time.time", return_value=140):
        Store(path, actor="b").claim_task(key, expected_revision=3)
    print(json.dumps(dict(task_id=key, **owner.audit())))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
