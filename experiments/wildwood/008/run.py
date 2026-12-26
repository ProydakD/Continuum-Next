"""Воспроизведение потери ответа: вывод CLI виден только судье."""
from collections import Counter
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
from itertools import product
import json
from pathlib import Path
import tempfile

from continuum_next import Store, cli
from continuum_next.demo import export_scenario


def invoke(path, key, file):
    args = ["--json", "--db", str(path), "--actor", "reader", "check-file", key, "sample", str(file),
            "--record", "--conditions", "local", "--rev", "8"]
    with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
        code = cli.main(args)
    response = json.loads(out.getvalue() or "{}")
    return code, response.get("recorded", False)


def trial(root, count, race):
    path = root / f"{count}-{race}.db"
    key = export_scenario(path)["task"]["id"]
    store = Store(path, actor="reader")
    start = store.claim_task(key, expected_revision=7)
    file = root / "input.csv"
    file.write_bytes(f"items\n{count}\n".encode())
    intended = sha256(file.read_bytes()).hexdigest()
    twin = False
    if race == "renew":
        store.renew_lease(key, expected_revision=8)
    elif race == "different":
        store.verify_source(key, "sample", expected_revision=8, conditions="local", reason="other",
                            sha256=sha256(b"items\n20\n").hexdigest())
    elif race == "twin":
        _, twin = invoke(path, key, file)
    code, own = (None, False) if race in ("absent", "twin") else invoke(path, key, file)
    reader = Store(path, actor="other")
    changes = reader.changes(start["updated_seq"], task_id=key)["events"]
    matches = False
    for event in changes:
        evidence = event["payload"].get("check", {})
        matches |= (event["action"] == "source_checked" and event["revision"] == start["revision"]+1
                    and event["actor"] == "reader" and evidence.get("target") == "sample"
                    and evidence.get("conditions") == "local" and evidence.get("sha256") == intended)
    delta = reader.handoff(key)["task"]["revision"] > start["revision"]
    return dict(cases=1, recorded=own, nonzero_but_recorded=bool(code and own), delta_wrong=delta != own,
                attributed_wrong=matches != own, equivalent_wrong=matches != (own or twin))


with tempfile.TemporaryDirectory() as work:
    totals, failures = Counter(), []
    for count, race in product((16, 17), ("absent", "none", "renew", "different", "twin")):
        result = trial(Path(work), count, race)
        totals.update(result)
        if result["attributed_wrong"]:
            failures.append([count, race])
    print(json.dumps(dict(metrics=totals, mistaken_identity=failures)))
