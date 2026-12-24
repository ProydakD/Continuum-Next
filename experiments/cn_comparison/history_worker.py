"""Ретроспективные узкие преобразования, не автономный агент. Без Git и выхода в сеть."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path


def transformed(source, issue):
    """Альтернативные реализации открытых задач, не чтение или применение будущего diff."""
    if issue == "publication":
        start = source.index("    def changes(")
        end = source.index("\n    def ", start + 10)
        before, body, after = source[:start], source[start:end], source[end:]
        body = body.replace("at_seq: int | None = None) -> dict:",
                            "at_seq: int | None = None, include_cursor: bool = False) -> dict:\n"
                            "        if type(include_cursor) is not bool:\n"
                            "            raise ValueError('include_cursor: expected bool')")
        body = body.replace('"cursor": cursor, "latest_seq": latest,',
                            '**(dict(cursor=cursor, latest_seq=latest) if at_seq is not None or include_cursor else {}),')
        return before + body + after
    if issue == "fixture":
        start = source.index("def _summary(")
        body = source[start:].replace(
            "    lines = lines[first:]",
            "    fixtures = {'setUp', 'asyncSetUp', 'tearDown', 'asyncTearDown'}\n"
            "    bad_setup = any(s.startswith('File ') and s.rsplit(', in ', 1)[-1] in fixtures\n"
            "                    for s in lines[:first])\n    lines = lines[first:]", 1)
        body = body.replace("            if failures == 1:",
                            "            if bad_setup:\n                return _Summary(None, 'Fixture failure')\n"
                            "            if failures == 1:", 1)
        return source[:start] + body
    if issue == "metadata":
        return source.replace('if record.get("collection", collection) != collection:',
                              'if record.get("collection", collection) != collection or '
                              'meta.get("collection", collection) != collection:', 1)
    if issue == "spacing":
        return source.replace("            self._expand_name(query)\n",
                              '            if len(query) <= 128:\n'
                              '                self._expand_name(re.sub("[\\t \\u00a0]+", " ", query))\n', 1)
    raise ValueError("outside supported task set")


def inspect(project, symptom):
    """Поиск по тексту до исправления. Воспоминание — подсказка о файле, не доказательство."""
    for module in project:
        if symptom in module.read_text(encoding="utf-8"):
            return module
    raise RuntimeError("no location")


def worker(request):
    from continuum_next import Store

    stage, task = request["stage"], request["task"]
    if stage == "handoff":
        writer = Store("transfer.db", actor="triage")
        for record in request["history"]:
            key = writer.create_task(record["title"], record["objective"], "Locate source")["id"]
            writer.claim_task(key, expected_revision=1)
            writer.checkpoint_task(key, record["module"], "Location found; change still needed.",
                                   expected_revision=2)
        return {"stored": len(request["history"])}
    history = []
    if stage == "resume":
        reader = Store("transfer.db", actor="developer")
        for card in reader.context(query=task["title"])["matches"]:
            history.append(reader.handoff(card["task_id"])["task"])
    elif stage == "full":
        history = request["history"]
    suggestions = [record["next_step"] for record in history]
    paths = sorted(Path("continuum_next").glob("*.py"))
    ordered = list(dict.fromkeys([Path(p) for p in suggestions if Path(p) in paths] + paths))
    candidate = inspect(ordered, task["anchor"])
    old = candidate.read_text(encoding="utf-8")
    new = transformed(old, task["issue"])
    if old == new:
        raise ValueError("no change")
    compile(new, str(candidate), "exec")
    candidate.write_bytes(new.encode())
    return dict(module=candidate.as_posix(), candidates_read=ordered.index(candidate) + 1,
                suggested=len(suggestions), location_first=bool(suggestions and suggestions[0] == candidate.as_posix()),
                patch_output=hashlib.sha256(candidate.read_bytes()).hexdigest())


if __name__ == "__main__":
    if not sys.flags.isolated or Path.home().resolve() != Path.cwd().resolve():
        raise SystemExit("use isolated launcher")

    def block(event, args):
        if event in {"socket.connect", "subprocess.Popen", "os.system"}:
            raise RuntimeError("offline worker")

    sys.addaudithook(block)
    sys.path.insert(0, str(Path.cwd()))
    print(json.dumps(worker(json.load(sys.stdin))))
