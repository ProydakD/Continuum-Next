"""Проверка из чистых профилей. Ключи, данные заданий и сеть не нужны."""
import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import controls


# Измерение загрузки в отдельном коротком процессе, без данных и поиска.
LOAD_ONLY = """
import json, sys
from time import perf_counter
from importlib.metadata import version
t = perf_counter()
from mempalace.embedding import get_embedding_function
embed = get_embedding_function(device="cpu", model="minilm")
loaded = perf_counter()
session = embed.model
tokenizer = embed.tokenizer
ready = perf_counter()
print(json.dumps({
    "python": sys.version.split()[0],
    "packages": {k: version(k) for k in ("mempalace", "chromadb", "tokenizers", "onnxruntime")},
    "providers": session.get_providers(),
    "import_and_construct_ms": round((loaded - t) * 1000, 3),
    "onnx_and_tokenizer_ms": round((ready - loaded) * 1000, 3),
}))
"""

PARAPHRASE = "motorcar repair mechanic"
LEXICAL = "swimming ocean sea tanker fishing boats lake distant ships water blue reusable"
NOTES = (
    "Garage fixes broken automobiles.",
    "Sailing yachts across the Mediterranean.",
    "Catching salmon on a river cruise.",
    "Deep marine exploration near reefs.",
    "The captain pointed toward a lighthouse.",
    "Anglers cast nets at the beach.",
    "Dolphins accompany a ferry to port.",
    "Trout angling off the coast of Alaska.",
    "River barges sail upstream to the trading post.",
    "Motorboats travel between tropical islands.",
    "Lifejackets protect passengers on a voyage.",
    "A sailor navigates heavy waves.",
    "Whales dive near the yacht.",
    "The Pacific is home to sharks.",
    "Scuba divers explore sunken wrecks.",
    "Freighters transport goods by maritime routes.",
    "Canoes glide across the reservoir.",
    "Sailboats are anchored in the harbor.",
    "Sailors work aboard a submarine.",
    "Cruise liners dock in a bay.",
    "Paddleboarding and surfing near the shore.",
    "Workers share reusable construction plans.",
)

UPDATE = "Отозвано: прежняя мастерская закрыта. Теперь ремонт у дилера. Версия 2."
OTHER = "Saffron rain gauge. Метеостанция у маяка."
SEARCH = {"wing": "project", "limit": 5, "candidate_strategy": "union"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(root):
    return {f.relative_to(root).as_posix(): digest(f) for f in sorted(root.rglob("*")) if f.is_file()}


def elapsed(t):
    return round((perf_counter() - t) * 1000, 3)


def summary(result):
    return {
        "vector_pool": result["total_before_filter"], "metric": result["distance_metric"],
        "top": [{k: hit[k] for k in ("drawer_id", "matched_via", "distance", "similarity",
                                     "bm25_score")} for hit in result["results"]],
    }


class Probe:
    def __init__(self, args):
        self.base = Path(tempfile.mkdtemp(dir=args.work))
        self.directory = self.base / "visible"
        self.directory.mkdir()
        self.options = dict(directory=self.directory, version=hashlib.sha256(b"").hexdigest(),
                            python=args.python, weights=args.weights, template=args.template)
        self.evidence = {
            "utc": datetime.now(timezone.utc).isoformat(),
            "hashes": {"controls.py": digest(Path(controls.__file__)), "test_controls.py": digest(Path(__file__)),
                       "handoff.md": digest(args.template), "MiniLM": controls.WEIGHTS},
            "sessions": [], "checks": {},
        }
        self.homes = set()

    @contextlib.contextmanager
    def session(self, arm, profile):
        record = {"arm": arm, "profile": profile, "calls_ms": []}
        self.evidence["sessions"].append(record)
        path = self.base / profile
        t = perf_counter()
        with controls.Memory(arm, profile=path, **self.options) as memory:
            record["start_ms"] = elapsed(t)
            self.memory = memory
            self.record = record
            if arm == "C":
                home = Path(memory._temp.name)
                assert home not in self.homes and not home.is_relative_to(path)
                self.homes.add(home)
                record["status"] = memory._server.status
                command = memory._server.process.args
                assert command == [self.options["python"], "-I", "-B", "-m", "mempalace.mcp_server",
                                   "--palace", path / "palace", "--backend", "chroma"]
            yield memory
            if arm == "C":
                t = perf_counter()
                memory._server.check_status()
                record["test_only_status_ms"] = elapsed(t)
                record["status_end"] = memory._server.status
            t = perf_counter()
        record["stop_ms"] = elapsed(t)
        if arm == "C":
            assert memory._server.process.returncode == 0 and not home.exists()
        record["bytes_after_close"] = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        assert not list(self.directory.iterdir())

    def call(self, operation, *, private=False, **kwargs):
        t = perf_counter()
        if private:
            # Негативная проверка альтернативной стратегии: только в этом тесте.
            assert operation == "mempalace_search" and kwargs["candidate_strategy"] == "vector"
            result = self.memory._server._tool(operation, kwargs)
        else:
            result = self.memory.call(operation, kwargs)
        duration = elapsed(t)
        self.record["calls_ms"].append([operation, duration])
        entry = dict(session=len(self.evidence["sessions"]), method=operation, args=kwargs,
                     response=result, test_only=private, ms=duration)
        serialized = json.dumps(entry, ensure_ascii=False, allow_nan=False)
        assert not any(str(p).replace("\\", "\\\\") in serialized for p in (self.base, self.options["weights"]))
        with (self.base / "calls.jsonl").open("a", encoding="utf-8", newline="\n") as out:
            out.write(serialized + "\n")
        return result

    def basics(self):
        with self.session("A", "absent") as no_memory:
            assert no_memory.hint == "" and no_memory.tools == []
            assert "error" in self.call("handoff_read")
        assert not (self.base / "absent").exists()
        self.evidence["checks"]["A"] = {"operations": 0, "profile": False}
        template = self.options["template"].read_text(encoding="utf-8")
        with self.session("B", "note"):
            assert self.call("handoff_read") == template
            index = self.call("handoff_search")
            assert [i["heading"] for i in index] == [
                "Состояние проекта", "Указатель по компонентам", "Решения", "Неудачные попытки",
                "Изменившиеся основания", "Следующий шаг"]
            assert self.call("handoff_section", heading="Решения", content="src/sun.py: лимит 8.")["saved"]
            assert self.call("handoff_section", heading="Солнце", content="~~~\n## Внутри кода\n~~~\n")["saved"]
            assert len(self.call("handoff_search")) == 7
            assert self.call("handoff_edit", old="лимит 8.", new="лимит 2, отменяет 8.")["saved"]
            assert self.call("handoff_search", query="SRC/SUN.PY")[0]["heading"] == "Решения"
            assert self.call("handoff_search", query="лУнА") == []
            assert "отменяет" in self.call("handoff_read", heading="Решения")
            assert "Внутри кода" in self.call("handoff_read", heading="Солнце")
            assert "error" in self.call("handoff_edit", old="##", new="!")
            assert "error" in self.call("handoff_read", heading="Луна")
            assert "error" in self.call("handoff_write", content=123)
            before = self.call("handoff_read")
        with self.session("B", "separate"):
            assert self.call("handoff_read") == template
            assert self.call("handoff_write", content=OTHER)["saved"]
        with self.session("B", "note"):
            assert self.call("handoff_read") == before and OTHER not in before
            corrected = "# Сводка\n## Решения\nПолностью отозвано.\n"
            assert self.call("handoff_write", content=corrected)["saved"]
        with self.session("B", "note"):
            assert self.call("handoff_read") == corrected
            assert self.call("handoff_search", query="лимит") == []
        assert list(snapshot(self.base / "note")) == ["handoff.md"]
        self.evidence["checks"]["B"] = {"initial_titles": len(index), "reopened": True,
                                           "edit": True, "replace": True, "isolated": True}

    def preflight(self):
        corrupt = self.base / "corrupt"
        (corrupt / "onnx").mkdir(parents=True)
        (corrupt / "onnx" / "config.json").write_bytes(b"{}")
        options = dict(self.options, weights=corrupt)
        try:
            with controls.Memory("C", profile=self.base / "reject", **options):
                raise AssertionError("Принята неверная контрольная сумма")
        except RuntimeError as err:
            assert "MiniLM" in str(err)
        self.evidence["checks"]["reject_bad_weights"] = True
        with tempfile.TemporaryDirectory(dir=self.base) as temp:
            t = perf_counter()
            env = controls._environment(Path(temp), self.options["weights"])
            setup = elapsed(t)
            probe = subprocess.run(
                [self.options["python"], "-I", "-B", "-c", LOAD_ONLY],
                cwd=self.directory, env=env, capture_output=True, timeout=120, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            metrics = json.loads(probe.stdout)
            assert metrics["providers"] == ["CPUExecutionProvider"]
            self.evidence["load_only"] = dict(metrics, environment_copy_hash_ms=setup)

    def copy(self, source, dest):
        src, dst = self.base / source, self.base / dest
        inventory = snapshot(src)
        assert all(name.startswith("palace/") or name == ".palace.mempalace.lock" for name in inventory)
        assert not any(name.endswith(".onnx") for name in inventory)
        shutil.copytree(src, dst)
        assert snapshot(dst) == inventory
        return inventory

    def palace(self):
        with self.session("C", "first"):
            assert self.call("mempalace_search", query=PARAPHRASE, **SEARCH) == {"empty": True, "results": []}
            assert "error" in self.call("mempalace_search", query=PARAPHRASE,
                                        **dict(SEARCH, candidate_strategy="vector"))
            assert "error" in self.call("mempalace_add_drawer", wing="project", room="engine",
                                        content=OTHER, source_file="../out.py")
            ids = []
            for number, content in enumerate(NOTES):
                row = self.call("mempalace_add_drawer", wing="project", room="engine",
                                content=content, source_file=f"src/{number}.py")
                assert row["success"]
                ids.append(row["drawer_id"])
            assert len(set(ids)) == len(NOTES)
        frozen = self.copy("first", "restart")
        root = self.base / "first/palace"
        # Только контроль созданного индекса после остановки сервера. Не поиск.
        uri = (root / "chroma.sqlite3").as_uri() + "?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
            dimension, = db.execute(
                "SELECT dimension FROM collections WHERE name='mempalace_drawers'"
            ).fetchone()
            assert dimension == 384
        identity = json.loads((root / "mempalace_embedder.json").read_text())["mempalace_drawers"]
        assert identity["model_name"] == "minilm"
        with self.session("C", "restart") as memory:
            assert memory._server.status["total_drawers"] == len(NOTES)
            semantic = self.call("mempalace_search", query=PARAPHRASE, **SEARCH)
            def words(text):
                return set(re.findall(r"\w+", text.lower()))
            assert not words(PARAPHRASE) & words(" ".join(NOTES))
            best = semantic["results"][0]
            assert best["drawer_id"] == ids[0] and best["matched_via"] == "drawer"
            assert best["bm25_score"] == 0 and best["similarity"] > 0
            assert self.call("mempalace_get_drawer", drawer_id=best["drawer_id"])["content"] == NOTES[0]
            lexical = self.call("mempalace_search", query=LEXICAL, **SEARCH)
            ablation = self.call("mempalace_search", query=LEXICAL.removesuffix(" reusable"), **SEARCH)
            vector = self.call("mempalace_search", private=True, query=LEXICAL,
                               **dict(SEARCH, candidate_strategy="vector"))
            assert lexical["total_before_filter"] == 15 and vector["total_before_filter"] == 20
            lexical_hit = lexical["results"][0]
            assert lexical_hit["drawer_id"] == ids[-1] and lexical_hit["matched_via"] == "bm25_backend"
            assert lexical_hit["bm25_score"] > 0 and lexical_hit["distance"] is None
            assert words(LEXICAL) & words(" ".join(NOTES)) == {"reusable"}
            for negative in (ablation, vector):
                assert len(negative["results"]) == 5
                assert not any(hit["drawer_id"] == ids[-1] for hit in negative["results"])
            revised = self.call("mempalace_update_drawer", drawer_id=ids[0], content=UPDATE)
            assert revised["success"] and revised["drawer_id"] == ids[0] and revised["revision_id"]
        self.copy("restart", "revised")
        with self.session("C", "other"):
            assert self.call("mempalace_search", query=PARAPHRASE, **SEARCH)["results"] == []
            other = self.call("mempalace_add_drawer", wing="project", room="engine",
                              content=OTHER, source_file="src/0.py")["drawer_id"]
            assert "error" in self.call("mempalace_get_drawer", drawer_id=ids[0])
            assert self.call("mempalace_get_drawer", drawer_id=other)["content"] == OTHER
            hits = self.call("mempalace_search", query=PARAPHRASE, **SEARCH)["results"]
            assert [item["drawer_id"] for item in hits] == [other]
        with self.session("C", "revised"):
            assert self.call("mempalace_get_drawer", drawer_id=ids[0])["content"] == UPDATE
            assert "error" in self.call("mempalace_get_drawer", drawer_id=other)
            hits = self.call("mempalace_search", query="мастерская", **SEARCH)["results"]
            assert any(row["drawer_id"] == ids[0] and UPDATE in row["text"] for row in hits)
            assert all(other != row["drawer_id"] and NOTES[0] not in row["text"] for row in hits)
        assert snapshot(self.base / "first") == frozen
        self.evidence["checks"]["C"] = {
            "drawers": len(ids), "sidecar": identity, "chroma_dimension": dimension,
            "search": SEARCH, "semantic": {"query": PARAPHRASE, "overlap": [], "target": NOTES[0],
                                          **summary(semantic)},
            "lexical": {"query": LEXICAL, "overlap": ["reusable"], "target": NOTES[-1], **summary(lexical)},
            "without_keyword": summary(ablation), "vector_only_candidates": summary(vector),
            "restored_update_id": ids[0], "separate_id": other, "bidirectional_isolation": True,
            "frozen_file_count": len(frozen), "snapshot_equal": True, "unique_homes": len(self.homes),
        }

    def run(self):
        t = perf_counter()
        self.basics()
        self.preflight()
        self.palace()
        self.evidence["elapsed_ms"] = elapsed(t)
        self.evidence["raw_sha256"] = digest(self.base / "calls.jsonl")
        self.evidence["result"] = "PASS"
        output = self.base / "proof.json"
        output.write_text(json.dumps(self.evidence, indent=2, ensure_ascii=False) + "\n",
                          encoding="utf-8", newline="\n")
        print("PASS", output.parent.name, self.evidence["elapsed_ms"], "ms")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Требуются включённые assert")
    parser = argparse.ArgumentParser()
    for flag in ("python", "weights", "template", "work"):
        parser.add_argument("--" + flag, type=Path, required=True)
    config = parser.parse_args()
    for name, value in vars(config).items():
        setattr(config, name, value.resolve(strict=True))
    probe = Probe(config)
    print("Probe", probe.base.name, flush=True)
    probe.run()
