"""E2 · шесть синтетических записок. По умолчанию ни сети, ни модели."""
from __future__ import annotations

import argparse
import json
from hashlib import sha256
from pathlib import Path
from time import perf_counter

from continuum_next.dependencies import digest
from continuum_next.dependency_text import text_proposals
from continuum_next.ledger import canonical, unique_fields
from .cn_dependencies_metrics import compare, score

ROOT = Path(__file__).resolve().parents[1]
INPUTS = [
    ("dev-export", ["export", "format", "compat"],
     "export requires format.\nexport supported by compat."),
    ("dev-delivery", ["batch", "daily", "cutoff", "inbox"],
     "Без cutoff результат batch нельзя считать корректным.\n"
     "Вопрос inbox пока не изучали, о его влиянии на batch ничего не известно."),
    ("dev-locale", ["locale", "calendar", "region"],
     "locale связан с calendar.\nlocale не требует region."),
    ("dev-client", ["client", "schema", "oracle", "snapshot"],
     "client requires schema.\nEither oracle or snapshot on its own is enough evidence for client."),
    ("dev-stock", ["stock", "depth", "count", "labels"],
     "stock подтверждается count.\nПока depth не проверен, принимать stock нельзя.\n"
     "Проверка labels для stock не нужна."),
    ("dev-mail", ["mail", "queue", "ttl", "badge", "ui"],
     "mail requires queue.\nqueue requires ttl.\nThe issue badge is related to ui, not to queue."),
]
# Только при подсчёте. Не включать в prompt, профиль или инструменты читателя.
EXPECTED = [
    [("export", "requires", "format", 1), ("export", "support", "compat", 2)],
    [("batch", "requires", "cutoff", 1)],
    [("locale", "related", "calendar", 1)],
    [("client", "requires", "schema", 1), ("client", "support", "oracle", 2),
     ("client", "support", "snapshot", 2)],
    [("stock", "support", "count", 1), ("stock", "requires", "depth", 2)],
    [("mail", "requires", "queue", 1), ("queue", "requires", "ttl", 2), ("badge", "related", "ui", 3)],
]
# Заранее записанные синтетические ответы для проверки интерфейса, не качество модели.
RECORDED = [
    '{"links":[{"source":"export","target":"format","relation":"requires","line":1}]}',
    '{"links":[{"source":"batch","target":"cutoff","relation":"requires","line":1}]}',
    '{"links":[{"source":"locale","target":"nonexistent","relation":"support","line":1}]}',
    '{"links":[{"source":"client","target":"oracle","relation":"support","line":2}]}',
    '{"links":[{"source":"stock","target":"depth","relation":"requires","line":2}]}',
    '{"links":[]}',
]
SCOPE = {"conditions": "synthetic", "version": "dev-v1"}
MODES = ("rules", "model", "hybrid")


def _prompt(note, symbols):
    captured = []
    text_proposals(note, symbols, **SCOPE, mode="model",
                   model=lambda value: captured.append(value) or '{"links":[]}')
    prompt, = captured
    if len(prompt.encode()) > 5500:
        raise ValueError("prompt exceeds pilot limit")
    return prompt


def _write(path: Path, value) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(canonical(value) + "\n")


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)


def _paths(live: bool) -> list[Path]:
    paths = [ROOT / "artifacts/cn-next-01/plan.json", Path(__file__), Path(__file__).with_name("cn_dependencies_metrics.py"),
             ROOT / "continuum_next/dependency_text.py", ROOT / "continuum_next/dependencies.py",
             ROOT / "continuum_next/ledger.py", ROOT / "continuum_next/privacy.py"]
    if live:
        paths.append(ROOT / "experiments/cn_reader.py")
    return paths


def _manifest(live: bool, metadata: dict) -> dict:
    return {"schema": "cn.e2.text/1", "live": live, "metadata": metadata,
            "source": {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest() for path in _paths(live)},
            "prompts": {f"e2-{i:03d}": digest(_prompt(note, symbols))
                        for i, (_, symbols, note) in enumerate(INPUTS, 1)},
            "pairing": "One response per input; hybrid reuses model output. Each execution billed once.",
            "scope": SCOPE, "assignment_limit": 6, "modes": list(MODES), "evaluation": "open synthetic pilot"}


def _evaluate(project, symbols, note, expected, response):
    truth = [{"from": src, "to": dst, "relation": rel, "scope": SCOPE, "site": {"line": ln}}
             for src, rel, dst, ln in expected]
    rows = []
    for mode in MODES:
        start = perf_counter()
        answer = response["text"] if response["status"] == "ok" else ""
        preview = text_proposals(note, symbols, **SCOPE, mode=mode, model=lambda _: answer)
        elapsed = (perf_counter() - start) * 1000
        if mode != "rules" and response["status"] != "ok":
            preview["issues"].append("reader_" + response["status"])
        rows.append({"project": project, "variant": mode, "processing_ms": elapsed,
                     "edges": preview["edges"], "issues": preview["issues"],
                     "comparison": compare(preview["edges"], truth)})
    return rows


def _recount(out: Path, manifest: dict) -> dict:
    rows, responses = [], []
    expected_paths = {name + ".json" for name in manifest["prompts"]}
    if {p.name for p in out.glob("e2-*.json")} != expected_paths:
        raise ValueError("missing or unexpected assignments")
    for i, (entry, expected) in enumerate(zip(INPUTS, EXPECTED, strict=True), 1):
        key = f"e2-{i:03d}"
        trial = _load(out / (key + ".json"))
        if (trial["assignment"] != key or trial["manifest"] != digest(manifest)
                or trial["prompt"] != manifest["prompts"][key] or trial["status"] != "done"
                or trial["checksum"] != digest(trial["response"])):
            raise ValueError("incomplete or incompatible assignment: " + key)
        response = trial["response"]
        responses.append(response)
        fresh = _evaluate(*entry, expected, response)
        for measured, saved in zip(fresh, trial["rows"], strict=True):
            measured["processing_ms"] = saved["processing_ms"]
            if measured != saved:
                raise ValueError("incompatible measurement")
        rows.extend(fresh)
    usage = {}
    for key in ("tokens_in", "tokens_out", "usd", "wait_ms"):
        usage[key] = sum(r[key] for r in responses) if all(r.get(key) is not None for r in responses) else None
    return {"manifest": digest(manifest), "live": manifest["live"], "usage": usage,
            "failed": sum(r["status"] != "ok" for r in responses),
            "variants": {mode: score([r for r in rows if r["variant"] == mode]) for mode in MODES}}


def run(out: Path, *, live: bool = False, resume: bool = False, recount: bool = False) -> dict:
    if recount:
        manifest = _load(out / "manifest.json")
        current = _manifest(manifest["live"], manifest["metadata"])
        if {**current, "source": manifest["source"]} != manifest:
            raise ValueError("changed inputs: recount on the original snapshot")
        return _recount(out, manifest)
    if live:
        from .cn_reader import metadata, read
        identity = metadata()
    else:
        identity = {"model": None, "source": "synthetic recordings; not model measurements"}
    manifest = _manifest(live, identity)
    if resume:
        if manifest != _load(out / "manifest.json"):
            raise ValueError("changed input or reader; cannot resume")
    else:
        out.mkdir(parents=True, exist_ok=False)
        _write(out / "manifest.json", manifest)
    for i, (entry, expected) in enumerate(zip(INPUTS, EXPECTED, strict=True), 1):
        key = f"e2-{i:03d}"
        path = out / (key + ".json")
        if resume and path.exists():
            previous = _load(path)
            if (previous["assignment"] != key or previous["manifest"] != digest(manifest)
                    or previous["status"] != "done" or previous["checksum"] != digest(previous["response"])):
                raise ValueError("incomplete assignment; resolve billing first: " + key)
            continue
        prompt = _prompt(entry[2], entry[1])
        trial = {"assignment": key, "manifest": digest(manifest), "prompt": digest(prompt),
                 "status": "in_flight"}
        _write(path, trial)
        response = read(prompt, key) if live else {"text": RECORDED[i - 1], "status": "ok",
                                                  "tokens_in": 0, "tokens_out": 0, "usd": 0, "wait_ms": 0}
        if response["status"] not in ("ok", "error", "timeout"):
            raise ValueError("unexpected reader status")
        trial.update(status="done", response=response, checksum=digest(response),
                     rows=_evaluate(*entry, expected, response))
        tmp = path.with_suffix(".tmp")
        _write(tmp, trial)
        tmp.replace(path)
        if live and response.get("usd") is None:
            raise ValueError("unknown cost; reconcile before resuming")
    result = _recount(out, manifest)
    summary = out / "metrics.json"
    if not summary.exists():
        _write(summary, result)
    elif _load(summary) != result:
        raise ValueError("saved totals differ")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--live", action="store_true", help="платный адаптер общего пилота, не более 6 вызовов")
    parser.add_argument("--resume", action="store_true", help="только после проверки статуса оплаты")
    parser.add_argument("--recount", action="store_true", help="пересчитать без сети")
    args = parser.parse_args()
    if args.recount and (args.live or args.resume):
        parser.error("--recount works alone")
    print(canonical(run(**vars(args))))
