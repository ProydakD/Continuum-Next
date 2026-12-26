"""Читаемое дополнение к решению: без записи в исходные артефакты и без изменения допуска."""
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "roles/prereg_review"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export():
    snapshot = ROOT / "snapshot.json"
    if digest(snapshot) != "0e44b587916e5986a6b6745df6ce987797a7302303a7c8f5bffa126108f38714":
        raise ValueError("Другой срез")
    lock = json.loads(snapshot.read_bytes())
    inputs = [REVIEW / "decision.json", REVIEW / "RUN.md", ROOT / "registration.json"]
    hashes = {p.relative_to(ROOT).as_posix(): digest(p) for p in inputs}
    if not all(lock["files"][p] == h for p, h in hashes.items()):
        raise ValueError("Нарушена связь отчёта и решения со срезом")
    raw = json.loads(inputs[0].read_bytes())
    if raw["series"] != lock["admission"] or raw["registration_sha256"] != hashes["registration.json"]:
        raise ValueError("Решение не соответствует регистрации")
    doc = inputs[1].read_text(encoding="utf-8").split("### Что проверено после фиксации", 1)[0]
    blocks = re.findall(r"^- \*\*([IV]+)\.\*\* (.+?)(?=^- \*\*|\Z)", doc, re.S | re.M)
    if [name for name, _ in blocks] != ["I", "II", "III", "IV", "V", "VI"]:
        raise ValueError("Проверьте разделы рецензента")
    series = {}
    for key, block in blocks:
        if raw["series"][key]["admit"] is not False:
            raise ValueError("Неожиданное изменение допуска")
        series[key] = {"admit": False, "reason_markdown": block.strip()}
    return {"scope": "Пояснения из отчёта, а не восстановление утраченных символов. Ссылки относительно roles/prereg_review/RUN.md.",
            "inputs_sha256": hashes, "snapshot_sha256": digest(snapshot), "series": series}


if __name__ == "__main__":
    sys.stdout.buffer.write((json.dumps(export(), ensure_ascii=False, indent=2) + "\n").encode())
