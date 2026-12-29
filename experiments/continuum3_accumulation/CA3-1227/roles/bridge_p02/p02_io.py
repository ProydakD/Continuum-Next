"""Формат закрытого хранилища; код исторического проекта здесь не импортируется."""
from hashlib import sha256
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
PRIVATE = LAB / "private" / HERE.name
IMAGE = "sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7"
DOCKER = [
    "docker", "run", "--pull", "never", "--network", "none", "--read-only",
    "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "128",
    "--user", "65534:65534", "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=350m,mode=1777",
    "--cpus", "1", "--memory", "768m", "--memory-swap", "768m",
    "--log-driver", "none", "-i", "--rm",
]
SOURCE = re.compile(r"src/sqlfluff/(?:[A-Za-z0-9_-]+/)*(?:[A-Za-z0-9_-]+\.(?:py|cfg|ini|sqlfluff)|py\.typed)")
TEST = re.compile(r"test/api/(?:__init__|classes_test|simple_test|info_test)\.py")


class InfrastructureError(RuntimeError):
    """Отсутствуют материалы, среда исполнения или достоверный результат."""


def sha(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def encode(row) -> bytes:
    return (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def blob_path(digest: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise InfrastructureError("Invalid material identifier")
    return PRIVATE / "objects" / digest[:2] / digest


def read(digest: str) -> bytes:
    path = blob_path(digest)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise InfrastructureError("Missing or unreadable bridge material") from exc
    if sha(raw) != digest:
        raise InfrastructureError("Bridge material checksum mismatch")
    return raw
