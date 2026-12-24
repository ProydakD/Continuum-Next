"""После первичного замера: чередование версий, только прогретый bootstrap().

Отдельная диагностика выброса на малой БД. Не заменяет основную серию.
"""
import argparse
from hashlib import sha256
import importlib.util
from itertools import permutations
import json
from pathlib import Path
import random
import shutil
import sys
import tempfile
from time import perf_counter


def load(name, root):
    source = root / "continuum_next/__init__.py"
    spec = importlib.util.spec_from_file_location(f"paired_{name}", source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("base", "start", "candidate", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.candidate.resolve()))
    from continuum_next import Store
    from experiments.cn_ops_scale import SIZES, fingerprint, require, seed, timings

    roots = {k: getattr(args, k).resolve() for k in ("base", "start", "candidate")}
    classes = dict(base=load("base", roots["base"]), start=load("start", roots["start"]), candidate=Store)
    report = dict(schema="cn.ops-interleaved/1", seed=20261224, exploratory=True,
                  sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                  source={name: fingerprint(root) for name, root in roots.items()}, series=[])
    rng = random.Random(report["seed"])
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        for size in SIZES:
            with tempfile.TemporaryDirectory() as work:
                root = Path(work)
                template = Store(root / "fixture.db", actor="reader")
                seed(template, size)
                expected, audit = template.bootstrap(), template.audit()
                stores = {}
                for name, client in classes.items():
                    # Отдельная побайтовая копия после закрытия всех соединений с шаблоном.
                    path = shutil.copyfile(template.path, root / f"{name}.db")
                    stores[name] = client(path, actor="reader", create=False)
                    require(stores[name].audit() == audit and stores[name].bootstrap() == expected, "drift")
                order = list(permutations(stores)) * 5
                rng.shuffle(order)
                samples = {key: [] for key in stores}
                for triple in order:
                    for name in triple:
                        tick = perf_counter()
                        answer = stores[name].bootstrap()
                        samples[name].append(perf_counter() - tick)
                        require(answer == expected, "different bootstrap")
                report["series"].append(dict(size=size, anchor=audit["anchor"], order=order,
                                             result_sha256=sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest(),
                                             timing={key: timings(values) for key, values in samples.items()}))
        require(report["source"] == {k: fingerprint(v) for k, v in roots.items()}, "version changed")
        json.dump(report, out, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
