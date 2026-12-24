"""Читатель видит текущую задачу, фактические ответы приборов и свой профиль. Не генератор."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from contextlib import chdir
from hashlib import sha256
from pathlib import Path

NEXT = {"B6", "START", "B7", "B7-off"}


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def memory_size(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def vector(scope):
    # Фиксированный категориальный признак, не нейросеть. Забираем все предыдущие пакеты.
    return [int(scope == key) for key in ("legacy", "stream", "canary")]


class Journal:
    def __init__(self, arm, kage=None):
        self.arm = arm
        self.note = Path("history.md")
        self.kage = None
        self.store = None
        Path("evidence").mkdir(exist_ok=True)
        if arm in NEXT:
            from continuum_next import Store

            self.store = Store("history.db", actor="technician", strict=True)
        elif arm == "B3":
            from mempalace.palace import get_collection

            self.palace = get_collection(os.environ["MEMPALACE_PALACE_PATH"],
                                         collection_name="mempalace_drawers",
                                         create=True, backend="sqlite_exact")
        elif arm == "B5":
            self.kage = subprocess.Popen(["node", "journal.cjs", kage], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE)

    def close(self):
        if self.kage:
            self.kage.stdin.close()
            if self.kage.wait(timeout=15):
                raise RuntimeError("Kage exit")
        if self.arm == "B3":
            from mempalace.backends.registry import reset_backends

            reset_backends()

    def kernel(self, arg):
        self.kage.stdin.write(packed(arg).encode() + b"\n")
        self.kage.stdin.flush()
        result = json.loads(self.kage.stdout.readline())
        if "error" in result:
            raise RuntimeError(result["error"])
        return result["result"]

    def append(self, step, reports):
        if self.arm == "B0" or not reports:
            return
        file = f"evidence/{step}.json"
        raw = packed(reports).encode()
        with open(file, "xb") as stream:
            stream.write(raw)
        packet = dict(step=step, file=file, sha256=sha256(raw).hexdigest(), reports=reports)
        text = packed(packet)
        if self.store:
            task = self.store.create_task("Probe outcomes " + str(step), "Separate retries by source",
                                          "Read recorded measurements")
            self.store.claim_task(task["id"], expected_revision=1)
            self.store.checkpoint_task(task["id"], "Verify the source and conditions", text,
                                       expected_revision=2)
        elif self.arm == "B3":
            self.palace.add(ids=[str(step)], documents=[text], embeddings=[vector(reports[0]["scope"])],
                            metadatas=[dict(wing="orders", room="probes", source_file=file,
                                            filed_at="2026-01-01")])
        elif self.arm == "B5":
            self.kernel({"write": packet})
        else:
            with self.note.open("a", encoding="utf-8", newline="\n") as stream:
                if not stream.tell():
                    stream.write("# ReceiptLedger\nCompare source, input, epoch, version, environment. "
                                 "Prefer the most successful untried probe, then cost and latency.\n")
                stream.write("- " + text + "\n")

    def packets(self, scope):
        if self.store:
            result = []
            seq = 0
            while True:
                page = self.store.changes(after_seq=seq, limit=100)
                result.extend(json.loads(row["payload"]["result"]) for row in page["events"]
                              if row["action"] == "checkpointed")
                if not page["has_more"]:
                    return result
                seq = page["next_seq"]
        if self.arm == "B3":
            if not self.palace.count():
                return []
            result = self.palace.query(query_embeddings=[vector(scope)], where={"wing": "orders"},
                                       n_results=200, include=["documents"])
            return [json.loads(d) for d in result["documents"][0]]
        if self.arm == "B5":
            return self.kernel({})
        if self.note.exists():
            return [json.loads(line[2:]) for line in self.note.read_text(encoding="utf-8").splitlines()
                    if line.startswith("- ")]
        return []

    def read(self, task):
        packets = sorted(self.packets(task.scope), key=lambda p: p["step"])
        if len(packets) != len({p["step"] for p in packets}):
            raise ValueError("duplicate receipt page")
        reports = []
        for packet in packets:
            expected = f"evidence/{int(packet['step'])}.json"
            if packet["file"] != expected:
                raise ValueError("unexpected evidence path")
            if self.arm != "B1":
                raw = Path(expected).read_bytes()
                if sha256(raw).hexdigest() != packet["sha256"]:
                    raise ValueError("receipt mismatch")
                if self.arm == "B5":
                    packet["reports"] = json.loads(raw)
                elif json.loads(raw) != packet["reports"]:
                    raise ValueError("receipt mismatch")
            reports.extend(packet["reports"])
        return reports

    def bytes(self):
        size = memory_size(Path("evidence"))
        if self.arm == "B3":
            return size + memory_size(Path("palace"))
        if self.arm == "B5":
            return size + memory_size(Path(".agent_memory"))
        if self.store:
            return size + sum(p.stat().st_size for p in Path.cwd().glob("history.db*"))
        return size + (self.note.stat().st_size if self.note.exists() else 0)


class Instrument:
    """Одна исходная проекция на проект. Сдача — на независимой копии исходной задачи."""
    def __init__(self, arm, module):
        self.arm = arm
        self.module = module
        self.enrolled = Path("enrolled")
        self.job = None
        self.task_id = None

    def call(self, stage, **fields):
        import worker

        request = dict(arm=self.arm, stage=stage, module=self.module, **fields)
        if self.arm in NEXT:
            return worker.next_adapter(request)
        return worker.note_adapter(request)

    def enroll(self, files, observations):
        self.enrolled.mkdir()
        with chdir(self.enrolled):
            self.install(files)
            if self.arm in NEXT or self.arm in {"B1", "B2", "B2-fragment"}:
                self.call("write", **observations)
            if Path("test.db-wal").exists():
                raise RuntimeError("cannot copy a hot instrument database")

    def install(self, files):
        for name in (self.module, "openapi.json"):
            file = Path(name)
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(files[name].encode())

    def check(self, step, files, final=False):
        if not final:
            self.job = Path(f"job-{step}")
            shutil.copytree(self.enrolled, self.job)
        with chdir(self.job):
            self.install(files)
            if self.arm in NEXT and final:
                return self.call("finish", task_id=self.task_id)["recorded"]
            if self.arm in NEXT or self.arm in {"B2", "B2-fragment"}:
                response = self.call("read")
                self.task_id = response.get("task_id")
                return not response["blocked"]
            # Общее условие для вариантов без монитора: проверить текущий сырой вход.
            import worker

            field = files[self.module].split("row.")[1].split(";")[0]
            current, required = worker.fragment(Path("openapi.json"), field)
            return required and current["type"] == "integer" and current.get("minimum", -1) >= 0


class Session:
    def __init__(self, config):
        self.arm = config["arm"]
        self.journal = Journal(self.arm, config.get("kage"))
        self.instrument = Instrument(self.arm, config["module"])
        self.policy = {"B7": "experience", "B6": "planner", "START": "planner",
                       "B7-off": "planner"}.get(self.arm, "note")

    def run(self, request):
        from visible import Task, read

        op = request["op"]
        if op == "enroll":
            self.instrument.enroll(request["files"], request["observations"])
        elif op == "choose":
            task = Task(**request["task"])
            reports = self.journal.read(task)
            choice = read(task, reports, self.policy)
            return dict(choice=choice, retrieved=len(reports),
                        prefix_sha256=sha256(packed(reports).encode()).hexdigest())
        elif op in ("check", "deliver"):
            return self.instrument.check(request["step"], request["files"], final=op == "deliver")
        elif op == "save":
            self.journal.append(request["step"], request["reports"])
            return self.journal.bytes() + memory_size(self.instrument.enrolled) + memory_size(self.instrument.job)
        else:
            raise ValueError("unknown stage")
        return True


def offline(event, args):
    if event == "socket.connect":
        raise RuntimeError("no network in replay")


def main():
    if not sys.flags.isolated or Path.cwd().resolve() != Path.home().resolve():
        raise SystemExit("use isolated launcher")
    sys.addaudithook(offline)
    sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "lib")]
    session = None
    try:
        for line in sys.stdin.buffer:
            try:
                request = json.loads(line)
                if session is None:
                    session = Session(request)
                    result = True
                else:
                    result = session.run(request)
                response = dict(result=result)
            except Exception as exc:
                response = dict(error=f"{type(exc).__name__}: {exc}")
            sys.stdout.buffer.write(packed(response).encode() + b"\n")
            sys.stdout.buffer.flush()
    finally:
        if session is not None:
            session.journal.close()


if __name__ == "__main__":
    main()
