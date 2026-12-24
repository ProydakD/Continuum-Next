"""Копия настоящего формата 2.6.0; запуск только в отдельном каталоге с установленным wheel."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from continuum_next import __version__, Store
from continuum_next.ledger import canonical
from continuum_next.planning import recommend

op, folder = sys.argv[1:]
work = Path(folder).resolve()
source, copy, meta = work / "original.db", work / "trial.db", work / "fixture.json"
scope = dict(version="v1", conditions="export-16")


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def seed():
    work.mkdir(parents=True, exist_ok=False)
    store = Store(source, actor="fixture")
    key = store.create_task("InventoryAudit", "Count", "Probe", version="v1")["id"]
    store.claim_task(key, expected_revision=1)
    entries = []
    for name in ("plan", "plan-failure"):
        path = Path(__file__).resolve().parents[2] / "examples" / (name + ".json")
        entries.extend(json.loads(path.read_bytes()))
    store.checkpoint_task(key, "check", "saved", entries=entries, expected_revision=2)
    store.backup(copy)
    manifest = dict(version=__version__, key=key, audit=store.audit(diagnostics=True),
                    source=fingerprint(source), backup=fingerprint(copy))
    meta.write_text(canonical(manifest), encoding="utf-8")
    print(canonical(manifest))


async def check():
    from mcp import Client, StdioServerParameters

    fixture = json.loads(meta.read_bytes())
    key = fixture["key"]
    store = Store(copy, actor="reader", create=False)
    assert store.audit(diagnostics=True) == fixture["audit"]
    packet = store.handoff(key)
    output = dict(audit=fixture["audit"], packet=sha256(canonical(packet).encode()).hexdigest())
    argv = ["-I", "-B", "-X", "utf8", "-m", "continuum_next", "--db", str(copy)]
    async with Client(StdioServerParameters(command=sys.executable, args=[*argv, "serve"]),
                      mode="legacy", read_timeout_seconds=45) as client:
        for i, (options, switches) in enumerate((
                ({}, []),
                (dict(objective="score"), ["--objective", "score"]),
                (dict(objective="one_probe"), ["--objective", "one_probe"]),
                (dict(compare_history=True), ["--compare-history"]),
                (dict(max_cost=0, max_risk=0, max_seconds=4),
                 ["--max-cost", "0", "--max-risk", "0", "--max-seconds", "4"]),
                (dict(retry_failed=["compare-1"], compare_history=True),
                 ["--retry-failed", "compare-1", "--compare-history"]))):
            expected = recommend(packet, **scope, **options)
            cli = subprocess.check_output(
                [sys.executable, *argv, "--json", "recommend", key, "--version", "v1",
                 "--conditions", "export-16", *switches], timeout=30)
            mcp = await client.call_tool("continuum_recommend", dict(task_id=key, **scope, **options))
            assert not mcp.is_error and expected == mcp.structured_content == json.loads(cli), i
            output[str(i)] = dict(options=options, choice=expected["recommended"],
                                  digest=sha256(canonical(expected).encode()).hexdigest())
    assert output["0"]["digest"] == output["1"]["digest"]
    assert store.audit(diagnostics=True) == fixture["audit"]
    assert fingerprint(source) == fixture["source"] and fingerprint(copy) == fixture["backup"]
    result = canonical(output)
    if op == "baseline":
        with (work / "expected.json").open("x", encoding="utf-8") as file:
            file.write(result)
    else:
        assert result == (work / "expected.json").read_text(encoding="utf-8")
    print(canonical(dict(version=__version__, mode=op, unchanged=True, checks=output)))


if op == "seed":
    seed()
else:
    asyncio.run(check())
