import argparse
import json
from pathlib import Path

from .audit import audit


def main():
    parser = argparse.ArgumentParser(description="Сверка манифеста реальных JS-задач VI")
    parser.add_argument("results", type=Path)
    parser.add_argument("--private", type=Path, help="Только для хранителя корпуса или независимого аудитора")
    args = parser.parse_args()
    print(json.dumps(audit(args.results, args.private), ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
