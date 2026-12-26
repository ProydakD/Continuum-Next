"""python -B -X utf8 -m experiments.continuum3_v6.retrieval --help"""

import argparse
from pathlib import Path

from .replay import save
from .run import collect


def main():
    parser = argparse.ArgumentParser(description="Серия V: открытый пилот или пересчёт в новом каталоге")
    parser.add_argument("--out", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--wheel", type=Path)
    source.add_argument("--dev-272", action="store_true")
    source.add_argument("--replay", type=Path)
    parser.add_argument("--dev", type=int, default=1)
    parser.add_argument("--check", type=int, default=1)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--final", type=int, default=0, help="только координатор после допуска")
    parser.add_argument("--nonce-file", type=Path)
    parser.add_argument("--reference", choices=("EXACT", "HYBRID"))
    args = parser.parse_args()
    if args.out.exists() and any(args.out.iterdir()):
        parser.error("output must be new or empty")
    if args.final:
        if not (args.wheel and args.nonce_file and args.reference) or args.final < 1:
            parser.error("final requires --wheel, --nonce-file and --reference")
    elif args.nonce_file or args.reference:
        parser.error("closed seed and reference only in registered final")
    if not args.replay:
        collect(args.out, wheel=args.wheel, dev=args.dev, check=args.check, final=args.final,
                reference=args.reference, nonce=args.nonce_file.read_bytes() if args.final else None,
                smoke=args.smoke)
    return 0 if save(args.replay or args.out, args.out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
