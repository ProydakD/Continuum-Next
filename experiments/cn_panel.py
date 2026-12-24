"""Открытая панель по рабочим клиентам. Не читает судейскую разметку и не вычисляет баллы."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from continuum_next import Store
from continuum_next.contracts import MANIFEST, accept, preview
from continuum_next.ledger import canonical, identifier, unique_fields
from continuum_next.watch import Watch, _path
from .cn_contract_reader import read


def dump(path: Path, obj: object):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(canonical(obj) + "\n")


def register(root: Path, targets: list) -> dict:
    report = preview(root, targets)
    if not report["ready"]:
        raise ValueError(f"incomplete initial inputs: {report['groups']}")
    accepted = accept(root, targets, db_path=root / "trial.db", digest=report["digest"])
    initial = {}
    for target in targets:
        key = target["id"]
        result = read(root, target["module"], finish=False)
        if result["action"] != "use" or result["card"]["task_id"] != accepted["tasks"][key]:
            raise RuntimeError(f"initial search or action failed: {key}")
        initial[key] = result
    return dict(report=report, accepted=accepted, initial=initial)


def session(root: Path, targets: list) -> list:
    modules = [t["module"] for t in targets]
    # Читатель не получает БД автора, код эксперимента с будущими входами или идентификаторы задач.
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "LANG", "LC_ALL"}}
    run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).with_name(
        "cn_contract_reader.py").resolve())], cwd=root, env=env, input=json.dumps(modules),
        encoding="utf-8", capture_output=True, timeout=180)
    if run.returncode:
        raise RuntimeError(f"reader failed ({run.returncode}): {run.stderr}")
    return json.loads(run.stdout)


def run_panel(panel: Path, out: Path) -> list:
    panel = panel.resolve(strict=True)
    if out.resolve().is_relative_to(panel.parent):
        raise ValueError("the output directory must be outside the input kit")
    out.mkdir(parents=True, exist_ok=False)
    (out / "traces").mkdir()
    base = panel / "base"
    targets = json.loads((base / "targets.json").read_bytes(), object_pairs_hook=unique_fields)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        seed = Path(tmp) / "seed"
        seed.mkdir()
        shutil.copyfile(_path(base, "openapi.json"), seed / "openapi.json")
        for path in (base / "src").rglob("*"):
            if path.suffix not in {".js", ".mjs", ".ts", ".mts", ".tsx", ".cjs"} or not path.is_file():
                continue
            relative = path.relative_to(base).as_posix()
            destination = seed / relative
            destination.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(_path(base, relative), destination)
        registered = register(seed, targets)
        dump(out / "registration.json", registered)
        db = Store(seed / "trial.db", create=False)
        for path in sorted((panel / "changes").glob("*.json")):
            case = identifier(path.stem)
            root = Path(tmp) / ("case-" + case)
            root.mkdir()
            shutil.copytree(seed / "src", root / "src")
            shutil.copyfile(seed / MANIFEST, root / MANIFEST)
            db.backup(root / "trial.db")
            shutil.copyfile(_path(panel, "changes/" + path.name), root / "openapi.json")
            watch = Watch(root / MANIFEST)
            signals = {signal["source"]: signal for signal in watch.observe()}
            reader = session(root, targets)
            for target, trace in zip(targets, reader, strict=True):
                key = target["id"]
                if trace["card"]["task_id"] != registered["accepted"]["tasks"][key]:
                    raise RuntimeError("reader found another task")
                group = registered["report"]["groups"][key]
                current = signals[group["source"]]
                origin = next(row for row in registered["report"]["signals"] if row["source"] == group["source"])
                name = f"traces/{case}-{key}.json"
                dump(out / name, dict(trace, case=case, client=key, source=current, original=origin,
                                      dependency=group, preview_digest=registered["report"]["digest"],
                                      measurement_counts=watch.stats))
                rows.append(dict(case=case, client=key, trace=name, action=trace["action"], finish=trace["finish"],
                                 recorded=trace["recorded"], reason=trace["reason"]))
            Store(root / "trial.db", create=False).audit()
    dump(out / "panel.json", dict(schema="cn.panel/1", rows=rows))
    return rows


def sample(root: Path) -> list:
    (root / "src").mkdir()
    (root / "src" / "count.mjs").write_text(
        "export function read(item) { const { units: count } = item; return count; }\n",
        encoding="utf-8", newline="\n")
    schema = {"type": "object", "required": ["units"],
              "properties": {"units": {"type": "integer", "minimum": 0}}}
    response = {"description": "OK", "content": {"application/json": {"schema": schema}}}
    dump(root / "openapi.json", {"openapi": "3.1.0", "info": {"title": "Items", "version": "1"},
                                 "paths": {"/items": {"get": {"responses": {"200": response}}}}})
    return [{"id": "count", "module": "src/count.mjs", "export": "read",
             "argument": 0, "input": "GET /items 200 application/json"}]


def demo() -> list:
    results = []
    for case in ("stable", "changed", "incomplete"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            targets = sample(root)
            record = register(root, targets)
            path = root / "openapi.json"
            if case == "changed":
                path.write_bytes(path.read_bytes().replace(b'"integer"', b'"string"'))
            if case == "incomplete":
                path.write_bytes(b'{"openapi":')
            trace, = session(root, targets)
            signal = Watch(root / MANIFEST).observe()[0]
            results.append(dict(case=case, projection=record["report"]["groups"]["count"]["analysis"]["projection"],
                                action=trace["action"], reason=signal["reason"], finish=trace["finish"],
                                recorded=trace["recorded"], revision=trace["after"]["revision"]))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.panel and args.out:
        rows = run_panel(args.panel, args.out)
        print(len(rows), "observations, sha256:", sha256((args.out / "panel.json").read_bytes()).hexdigest())
    elif not args.panel and not args.out:
        print(json.dumps(demo(), indent=2))
    else:
        parser.error("supply both --panel and --out for the public panel")


if __name__ == "__main__":
    main()
