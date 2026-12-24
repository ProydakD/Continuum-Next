"""Независимый B4 smoke. По умолчанию — без соединения, только настоящий Python-клиент."""
from __future__ import annotations

import argparse
import inspect
import json
import subprocess
import sys
import tempfile
import uuid
from importlib.metadata import version
from pathlib import Path


def check(request):
    from hindsight_client import Hindsight

    if version("hindsight-client") != "1.4.1":
        raise RuntimeError("expected Hindsight 1.4.1")
    if request["stage"] == "inspect":
        methods = {}
        for name in ("get_version", "create_bank", "retain", "recall", "reflect", "close"):
            sig = inspect.signature(getattr(Hindsight, name))
            fields = getattr(sig.return_annotation, "model_fields", {})
            methods[name] = dict(arguments=list(sig.parameters), response=list(fields))
        return dict(version="1.4.1", methods=methods, connected=False)
    port, bank = request["port"], request["bank"]
    if not 1024 <= port <= 65535 or not bank.startswith("cn-dev-"):
        raise ValueError("isolated test bank required")
    client = Hindsight(base_url=f"http://127.0.0.1:{port}", timeout=45)
    try:
        if client.get_version().api_version != "1.4.1":
            raise ValueError("server version mismatch")
        if request["stage"] in ("write", "change"):
            if request["stage"] == "write":
                client.create_bank(bank_id=bank, name=bank)
            receipt = client.retain(bank_id=bank, content=request["observation"], context="Order schema",
                                    document_id="order-contract", retain_async=False)
            if not receipt.success or receipt.bank_id != bank or receipt.var_async:
                raise RuntimeError("no synchronous confirmation")
            return dict(stored=receipt.items_count, usage=receipt.usage and receipt.usage.model_dump())
        query = "What is the current declared type of the order count?"
        hits = client.recall(bank_id=bank, query=query, max_tokens=1024)
        summary = client.reflect(bank_id=bank, query=query, max_tokens=512, budget="low")
        if not hits.results or not summary.text:
            raise RuntimeError("no recall or reflection")
        return dict(results=[hit.text for hit in hits.results], summary=summary.text,
                    usage=summary.usage and summary.usage.model_dump())
    finally:
        client.close()


def main():
    from .sandbox import environment, packed

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dedicated-offline-port", type=int,
                        help="Отдельный подготовленный оператором стенд 1.4.1, без внешнего API.")
    parser.add_argument("--confirm-unmetered-local-only", action="store_true")
    cfg = parser.parse_args()
    port = cfg.dedicated_offline_port
    if cfg.confirm_unmetered_local_only != bool(port):
        parser.error("real smoke requires dedicated port AND offline confirmation")
    stages = ("write", "read", "change", "review") if port else ("inspect",)
    result = dict(admitted_to_series=False, bank="cn-dev-" + uuid.uuid4().hex,
                  all_server_costs_known=False, stages={})
    with tempfile.TemporaryDirectory() as work, cfg.out.open("xb") as file:
        root = Path(work).resolve()
        (root / "check.py").write_bytes(Path(__file__).read_bytes())
        try:
            for stage in stages:
                request = dict(stage=stage, bank=result["bank"], port=port)
                if stage in ("write", "change"):
                    kind = "integer" if stage == "write" else "string"
                    request["observation"] = "The order count is now declared as " + kind + "."
                process = subprocess.run([cfg.python.resolve(), "-B", "-I", "-X", "utf8", "check.py", "--child"],
                                         input=packed(request), cwd=root, env=environment(root),
                                         capture_output=True, timeout=160)
                if process.returncode:
                    raise RuntimeError(f"B4 isolated {stage} failed, no result claimed")
                result["stages"][stage] = json.loads(process.stdout)
        finally:
            file.write(packed(result) + b"\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"] and sys.flags.isolated and Path.home().resolve() == Path.cwd().resolve():
        packet = json.load(sys.stdin)

        def restrict(event, args):
            if event == "socket.connect" and (not packet["port"] or args[1] != ("127.0.0.1", packet["port"])):
                raise RuntimeError("outside test bank")

        sys.addaudithook(restrict)
        print(json.dumps(check(packet)))
    else:
        main()
