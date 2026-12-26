"""Минимальный различитель семантики между локальными ревизиями."""
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def ask_release(archive):
    sys.path[:0] = [archive, str(Path("tests").resolve())]
    from test_273_pairs import ask, current, link, packet, plan, reading, fact
    from test_274_cursor import legacy_stamp, TARGET
    from test_270_planning import packet as make
    from continuum_next.planning import recommend

    def trials(name):
        links = [link("now", "scan.b", "main"), link("past", name, "main")]
        good = reading(name, "b", "yes")
        designs = [plan(name, "scan"), plan("alias", "scan")]
        opposite = reading("alias", "a", "no")
        foreign = fact("extra", "a", "contradicts", conditions="stage")
        local = fact("local", "b", "contradicts", project_version="v1")
        answers = {}
        for label, more in [("plain", []), ("old", [local]), ("alias", opposite),
                            ("alias_stage", opposite + [foreign])]:
            result = ask(current(), packet("past", designs, good + more), links)
            answers[label] = result["recommended"]
        query = make(name)
        options = dict(history=[], objective="note_rank", strict=True, compare_history=True)
        try:
            recommend(query, **options, **TARGET, snapshot=legacy_stamp(query, options))
            answers["legacy"] = True
        except ValueError as exc:
            if "snapshot changed" not in str(exc):
                raise
            answers["legacy"] = False
        return answers

    return [trials("first"), trials("replica")]


def probe(revision):
    with tempfile.TemporaryDirectory() as work:
        path = str(Path(work) / "sources.zip")
        subprocess.run(["git", "archive", "--format=zip", "-o", path, revision, "continuum_next"], check=True)
        return json.loads(subprocess.check_output([sys.executable, "-IB", __file__, path]))


def main():
    releases = ("5b0cf7c", "d6d8f3f", "f61f5d3", "e80a19d")
    matrix = {key: probe(key) for key in releases}
    names = list(matrix[releases[0]][0])

    def distinguishes(keys, replicate):
        return {pair for pair in itertools.combinations(releases, 2)
                if any(matrix[pair[0]][replicate][k] != matrix[pair[1]][replicate][k] for k in keys)}

    full = distinguishes(names, 0)
    minimum = next(subset for width in range(len(names) + 1)
                   for subset in itertools.combinations(names, width) if distinguishes(subset, 0) == full)
    return dict(training={rev: values[0] for rev, values in matrix.items()}, minimum=minimum,
                plain_pairs=len(distinguishes(["plain"], 0)), full_pairs=len(full),
                uncovered_test_pairs=sorted(distinguishes(names, 1) - distinguishes(minimum, 1)),
                changed_on_rename=[rev for rev, (a, b) in matrix.items() if a != b])


if __name__ == "__main__":
    print(json.dumps(ask_release(sys.argv[1]) if len(sys.argv) > 1 else main()))
