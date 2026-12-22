"""Опыт 071. Сравнение архивных списков ID и состояний из корня проверяемого снимка."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from continuum_next import context, search, search_index
from experiments import comparison


def compare(group: str):
    folder = Path("artifacts", group)
    plan = json.loads((folder / "plan.json").read_bytes())
    original = json.loads((folder / "retrieval.json").read_bytes())["continuum"]["rows"]
    current = comparison._continuum(plan)["rows"]
    if current.keys() != original.keys():
        raise ValueError("different questions")
    return {field: [key for key, row in current.items() if row[field] != original[key][field]]
            for field in ("ids", "states")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mask", action="store_true", help="исключить changed только из поискового документа")
    args = parser.parse_args()
    document = search.document

    def masked(packet):
        rows = [dict(row, verification=None) if (row.get("verification") or {}).get("verdict") == "changed"
                else row for row in packet["evidence"]]
        return document(dict(packet, evidence=rows))

    with ExitStack() as stack:
        if args.mask:
            for module in (context, search_index, search):
                stack.enter_context(patch.object(module, "document", masked))
        print(json.dumps({group: compare(group) for group in ("comparison-01", "comparison-02")}))


if __name__ == "__main__":
    main()
