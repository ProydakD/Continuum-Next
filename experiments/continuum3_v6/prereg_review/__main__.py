"""Проверки перед решением рецензента. Не выдаёт допуск и не запускает ветви."""

import argparse
import hashlib
import json
import math
from pathlib import Path


PROTOCOL = "continuum.transfer/6"
BASE = "b0741a9e134ab46352cd19805a2048eb46646940"
WHEEL = "artifacts/cn-273/accepted/wheel/continuum_next-2.7.3-py3-none-any.whl"
DOCS = (
    "START.md", "TEAM.md", "agents/prereg_review.toml", "API.md", "profiles/runtime.json",
    "profiles/metrics.json", "evidence/README.md", "evidence/design.json",
    "research/TRANSFER6.md", "research/I-PROVENANCE.md", "research/II-PERFORMANCE.md",
    "research/III-MIGRATIONS.md", "research/IV-SESSIONS.md", "research/V-RETRIEVAL.md",
    "research/VI-DECISIONS.md",
)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def rejects(n: int, gain: float, goal: float, guard: bool) -> bool:
    """Равные d_i максимизируют E при фиксированном среднем (AM–GM для каждой ставки)."""
    weight = 0.999 if guard else 0.5
    ratio = (gain - goal) / (1 + goal)
    terms = [math.log(weight) + n * math.log1p(0.999 * ratio)]
    for k in range(1, 17):
        terms.append(math.log((1 - weight) / 16) + n * math.log1p(ratio / 2**k))
    peak = max(terms)
    return peak + math.log(math.fsum(math.exp(x - peak) for x in terms)) >= math.log(480)


def required(gain: float, goal: float, guard: bool) -> int | None:
    if gain <= goal:
        return None
    left, right = 0, 1
    while not rejects(right, gain, goal, guard):
        left, right = right, right * 2
    while left + 1 < right:
        middle = (left + right) // 2
        if rejects(middle, gain, goal, guard):
            right = middle
        else:
            left = middle
    return right


def best_lower(n: int, guard: bool) -> float:
    if n < 1:
        raise ValueError("Нет назначений")
    left, right = -1.0, 1.0
    for _ in range(54):
        mid = (left + right) / 2
        if rejects(n, 1.0, mid, guard):
            left = mid
        else:
            right = mid
    return left


def preflight(kit: Path, families: Path) -> dict:
    design = json.loads((kit / "profiles/metrics.json").read_bytes())
    metrics = design["metrics"]
    if (design["protocol"], design["family_alpha"], design["tails"], len(metrics)) != (PROTOCOL, .05, 2, 12):
        raise ValueError("Неверное семейство сравнений")
    bounds = {}
    for metric, spec in metrics.items():
        if spec["measure"] == "difference":
            guard = metric.endswith("_guard")
            bounds[metric] = {
                str(g): required(g, spec["minimum"], guard)
                for g in (0, .05, .06, .08, .1, .125, .25, .5, 1)
            }
    counts = {}
    seen = set()
    for line in families.read_bytes().splitlines():
        row = json.loads(line)
        series, split = row["series"], row["split"]
        if split not in {"dev", "check", "admit"}:
            raise ValueError("Ожидался только открытый реестр")
        for field in ("project", "group", "content_sha256", "structure_sha256"):
            key = series, field, row[field]
            if not row[field] or key in seen:
                raise ValueError(f"Пустое или повторное поле {series}:{field}")
            seen.add(key)
        by_split = counts.setdefault(series, {})
        by_split[split] = by_split.get(split, 0) + 1
    sizes = {6, *(c["check"] for s, c in counts.items() if s in bounds and "check" in c)}
    return {
        "scope": "Necessary bounds only; not power, completed observations or approval",
        "kit": {doc: digest(kit / doc) for doc in DOCS},
        "families_sha256": digest(families), "open_family_counts": counts,
        "minimum_projects_at_fixed_mean_gain": bounds,
        "all_wins_lower": {str(n): {"primary": best_lower(n, False), "guard": best_lower(n, True)}
                           for n in sizes},
    }


def unique_keys(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Повтор ключа в регистрации")
    return result


def check_files(base: Path, files: dict) -> int:
    if not files:
        raise ValueError("Пустой список файлов")
    root = base.resolve(strict=True)
    for name, expected in files.items():
        if not name or ":" in name or "\\" in name or any(x in ("", ".", "..") for x in name.split("/")):
            raise ValueError(f"Недопустимый путь: {name}")
        file = (root / name).resolve(strict=True)
        if not file.is_relative_to(root) or not file.is_file() or digest(file) != expected:
            raise ValueError(f"Файл не совпадает с регистрацией: {name}")
    return len(files)


def seal(root: Path, kit: Path, expected: str) -> dict:
    raw = (root / "artifacts/continuum3-v6/registration.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Регистрация не совпадает с переданным отдельно SHA-256")
    record = json.loads(raw, object_pairs_hook=unique_keys)
    if (record["protocol"] != PROTOCOL or record["base"] != BASE
            or record["owner_hold"] is not True or record["budget_usd"] != 10
            or not record["utc"] or not record["environment"] or not record["scope"]):
        raise ValueError("Не совпадают условия регистрации")
    wheel = digest(root / WHEEL)
    if record["wheel_sha256"] != wheel:
        raise ValueError("Не совпадает принятый wheel")
    return {
        "scope": "Frozen byte identity, not completeness or approval",
        "registration_sha256": expected, "wheel_sha256": wheel, "utc": record["utc"],
        "kit_files": check_files(kit, record["kit"]), "root_files": check_files(root, record["files"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--expected", help="Внешний SHA-256 регистрации; без него только открытый дизайн")
    args = parser.parse_args()
    if args.expected is None:
        name = "preflight.json"
        result = preflight(args.kit, args.root / "artifacts/continuum3-v6/roles/stats/families.jsonl")
    else:
        name = "seal.json"
        result = seal(args.root, args.kit, args.expected)
    args.out.mkdir(parents=True, exist_ok=False)
    output = args.out / name
    output.write_bytes(json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                                  allow_nan=False).encode())
    print(name, digest(output))


if __name__ == "__main__":
    main()
