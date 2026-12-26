from argparse import ArgumentParser
from pathlib import Path

from .replay import replay


def main():
    parser = ArgumentParser(description="Сверка локального корпуса IV в новом каталоге")
    parser.add_argument("--source", type=Path,
                        default=Path("artifacts/continuum3-v6/roles/corpus"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--measure", action="store_true",
                        help="Повторить просмотренные заранее JS-пробы в локальном Docker")
    args = parser.parse_args()
    checks = replay(args.source, args.out, remeasure=args.measure)
    print(f'IV/1: {checks["cases"]} cases, {checks["observations"]} observations, '
          f'final=0, measured={args.measure}, index={checks["index_sha256"]}')


if __name__ == "__main__":
    main()
