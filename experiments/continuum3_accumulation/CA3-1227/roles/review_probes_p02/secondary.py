"""Один запуск дополнительной проверки на выбранной позиции, в отдельном процессе p02."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from portable import HERE, check_registry, evaluate, identity, require, sha
from p02_review import check_once, materials, problem


def assess(key: str, edits: dict[str, bytes]) -> dict:
    require(HERE == ROOT, "isolated p02 process required")
    raw = (ROOT / "REGISTER.json").read_bytes()
    reg = json.loads(raw)
    check_registry(reg)
    mask = json.loads((ROOT / "mask.json").read_bytes())
    require(mask["register"] == sha(raw), "foreign control mask")
    match = sha(key.encode())
    for row in reg["rows"]:
        if row["key_sha"] == match and identity(row) in mask["selected"]:
            break
    else:
        raise KeyError("key not selected")
    try:
        controls = materials(row)
        require(key == controls[1]["key"], "mismatched key")
        controls[0].snapshot(controls[1])
        marks = check_once(row, controls, edits)
    except Exception:
        marks = problem()
    return evaluate(row["cases"], marks)
