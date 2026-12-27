import json
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

from continuum_next.memory import ProjectStore


class StopBeforeWrite(Exception):
    pass


def trace(kind, version, explicit=None):
    project = SimpleNamespace(location=SimpleNamespace(kind=kind),
                              revision="b" * 40 if kind == "git" else None)
    stub = SimpleNamespace(strict=False, project=project)
    with patch("continuum_next.memory._note_key", side_effect=StopBeforeWrite) as event:
        try:
            ProjectStore.remember(stub, "Tide", "note", observation="measured",
                                  source="file", conditions="local", version=version,
                                  project_version=explicit)
        except StopBeforeWrite:
            task, entries = event.call_args.args
            return task.get("version"), entries[1]["version"]
    raise AssertionError("no event")


def trial():
    domains = []
    errors = simple = 0
    sha = "a" * 40
    for kind, version, explicit in product(("git", "folder"), ("v1", sha), (None, "v2")):
        task, source = trace(kind, version, explicit)
        baseline = explicit or ("b" * 40 if kind == "git" else None)
        expected = sha if kind == "git" and version == sha and not explicit else baseline
        errors += (task, source) != (expected, version)
        simple += (task, source) != (baseline, version)
        domains.append([kind, "sha" if version == sha else "tag", bool(explicit),
                        "dual" if task == source else "source"])
    print(json.dumps(dict(domains=domains, errors=errors, baseline_errors=simple)))


if __name__ == "__main__":
    trial()
