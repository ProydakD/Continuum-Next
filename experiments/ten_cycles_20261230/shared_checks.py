"""Проверка общей версии на локальных корпусах из memory_outcomes_20261229."""
from collections import Counter
from hashlib import sha256
from itertools import pairwise

from continuum_next.recheck import _bundle
from experiments.memory_outcomes_20261229.compare import corpora


VERSION_KEYS = {
    "package.json": ("version",),
    "pyproject.toml": ("project", "version"),
    "Cargo.toml": ("package", "version"),
}


def main():
    if not __debug__:
        raise RuntimeError("Для сверки нужны включённые assert")
    counts = Counter()
    for repo, expected, filename, files, fields in corpora(False):
        digest = sha256(b"".join(sha256(raw).digest() for raw in files)).hexdigest()
        assert digest == expected, (repo, digest)
        records = [fields(raw) if filename == "package.json" else fields(filename, raw) for raw in files]
        version = VERSION_KEYS[filename]
        for old, new in pairwise(records):
            counts["transitions"] += 1
            changed = {key for key in old if old[key] != new.get(key)}
            shared = [str(version)] if version in changed else []
            counts["shared"] += len(shared)
            clients = sorted(str(key) for key in changed if key != version)
            cases = [[frozenset([uid])] for uid in shared]
            cases.extend([frozenset([uid]) for uid in shared + [client]] for client in clients)
            for budget in range(9):
                # У версии есть и собственный вывод. Каждый следующий шаг закрывает ещё один.
                wanted = sorted((shared + clients)[:budget])
                actual = _bundle(cases, budget)
                assert actual == dict(max_checks=budget, check_ids=wanted, would_clear=len(wanted),
                                      total=len(changed), manual=0, method="exact"), (repo, actual)
                counts["solved"] += 1
    assert counts == Counter(transitions=44, shared=23, solved=396)
    print(dict(counts))


if __name__ == "__main__":
    main()
