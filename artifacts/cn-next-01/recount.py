"""Автономная сверка локального запуска. Не создаёт профиль и не вызывает API."""
import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from experiments.cn_costs import account, load, require
from experiments.cn_results import summarize, verify_inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--full", action="store_true", help="заново пересчитать все пары и интервалы R5")
    modes.add_argument("--receipts", action="store_true", help="только подсчёт исходных квитанций и их связей")
    args = parser.parse_args()
    if args.receipts:
        trials, costs = account(HERE)
        require(costs == load(HERE / "costs.json") and trials == (HERE / "trials.jsonl").read_bytes(),
                "merged cost ledger mismatch")
        print(costs["paid_pilot"])
        return
    count = verify_inventory(HERE)
    actual = summarize(HERE, full=args.full)
    require(actual == load(HERE / "metrics.json"), "run summary mismatch")
    print("verified files:", count)
    print("engineering:", actual["engineering"]["panel"])
    for name, result in actual["series"].items():
        print(name, "assigned:", result["assigned"], "failures:", result["failures"])
    print("pilot:", actual["pilot"])
    print("OK (offline)")


if __name__ == "__main__":
    main()
