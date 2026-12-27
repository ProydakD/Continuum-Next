"""Run offline with frozen token counts of *test strings* or with the live local tokenizer."""
import argparse
import unittest

from . import meter
from .files import ROOT, dump, read, sha

FIXTURE = ROOT / "tests" / "token-vectors.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capture-vectors", type=str)
    mode.add_argument("--local-tokenizer", action="store_true")
    args = parser.parse_args()
    measured = {}
    real = meter.estimate
    lookup = read(FIXTURE) if not args.capture_vectors else {}

    def counted(text):
        key = sha(text)
        if args.capture_vectors or args.local_tokenizer:
            result = real(text)
            if args.local_tokenizer and lookup.get(key) != result:
                raise ValueError(f"{key}: local tokenizer drift")
        elif key in lookup:
            result = lookup[key]
        else:
            raise ValueError(f"Unknown test vector {key}; recompute with a real tokenizer first")
        measured[key] = result
        return result

    # Only for the test process and the exact fixed synthetic strings.
    # No replacement of reader responses, API usage, registered scores or source snapshots.
    meter.estimate = counted
    suite = unittest.defaultTestLoader.discover("tests")
    outcome = unittest.TextTestRunner(verbosity=2).run(suite)
    if not outcome.wasSuccessful():
        raise SystemExit(1)
    if not measured:
        raise ValueError("Token boundary tests were not run")
    if args.capture_vectors:
        dump(args.capture_vectors, measured)
    print("Fixed o200k_base test inputs:", len(measured),
          "real" if args.capture_vectors or args.local_tokenizer else "offline vectors")


if __name__ == "__main__":
    main()
