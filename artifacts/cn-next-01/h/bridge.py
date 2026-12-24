"""Регистрация первым кандидатом, открытие новой сессией второго на том же тестовом журнале."""
from pathlib import Path
import tempfile
import gzip
import sys
import shutil

from audit import HERE, packed, run, stage, version, utc, save


def exercise(folder, before, after):
    stage(before, folder)
    (folder / "test.mjs").write_text("export const read = obj=>obj.count;")
    schema = dict(type="object", required=["count"], properties={"count": dict(type="integer", minimum=0)})
    response = dict(description="ok", content={"application/json": {"schema": schema}})
    doc = dict(openapi="3.1.0", info=dict(title="stock", version="100"),
               paths={"/inventory": {"get": {"responses": {"200": response}}}})
    save(folder / "openapi.json", doc)
    save(folder / "targets.json", [dict(id="entry", module="test.mjs", argument=0, export="read",
                                        input="GET /inventory 200 application/json")])
    out = {"initial": run(folder, ["reader.py"])}
    next_folder = folder / "second"
    stage(after, next_folder)
    for name in ("openapi.json", "targets.json", "test.mjs", "state.sqlite3", "continuum.contracts.json"):
        shutil.copyfile(folder / name, next_folder / name)
    out["second"] = run(next_folder, ["reader.py", "test.mjs"])
    return out


if __name__ == "__main__":
    before, after = map(Path, sys.argv[1:3])
    out = dict(utc=utc(), before=version(before), after=version(after))
    with tempfile.TemporaryDirectory(prefix="cnH-bridge-") as directory:
        out["results"] = exercise(Path(directory), before, after)
    with gzip.open(HERE / (sys.argv[3] + ".json.gz"), "xb") as file:
        file.write(packed(out) + b"\n")
    for k, row in out["results"].items():
        print(k, row["exit"], row["stderr"])
        if row["exit"] == 0:
            s = row["stdout"]
            view = s["before"]["entry"] if k == "initial" else s["first"]
            claim = view["matches"][0]["claims"][-1]
            print(claim["action"], claim["reasons"], s.get("refused"))
