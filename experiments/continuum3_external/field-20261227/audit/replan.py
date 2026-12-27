"""Дополнительная сверка: повторить назначения и оба текста без финальных ключей или новых ответов."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from src.files import CONFIG, ROOT, dump, jsonl, sha, write
from src.freeze import ANCHORS, FINAL, INPUTS, KEYS, REFERENCE_OUTPUT, check, validate
from src.readers import RAW, REG, jobs, make_plan, prompts, script


def local_only():
    # Не разрешать библиотеке пополнять кэш для отсутствующего словаря.
    folder = os.environ.get("TIKTOKEN_CACHE_DIR")
    path = Path(folder or "") / "fb374d419588a4632f3f557e76b4b70aebbca790"
    expected = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    if not folder or not path.is_file() or sha(path) != expected:
        raise ValueError("Provide the original o200k_base cache via TIKTOKEN_CACHE_DIR")
    return str(path.parent.resolve())


def generate(turn):
    """Только в отдельном дереве, куда скопирован пакет до начала прогона."""
    if Path.cwd().resolve() != ROOT or (ANCHORS / "before-run.zip").exists():
        raise ValueError("Require a fresh scratch directory")
    if any((ROOT / path).exists() for path in KEYS | REFERENCE_OUTPUT) or list(RAW.glob("*/2.json")):
        raise ValueError("Answers present in reconstruction")
    if turn == 1:
        from src.arm_b.trial import plan
        from src.arm_c.plan import register

        if RAW.exists():
            raise ValueError("Existing reader materials")
        plan("heldout")
        register("heldout")
        make_plan("transfer")
        for stage in ("context", "known"):
            make_plan(stage, arms=["combined", "target"], repeats=1, budget=5120)
        make_plan("metered", arms="combined target dialog codec native pages fit_compact".split(),
                  repeats=3, budget=5120)
        jsonl(REG / "invitations.jsonl", [
            dict(session_id=j["session_id"], wave=stage, turn=t,
                 prompt=script(j["session_id"], t), config=CONFIG)
            for stage in FINAL for j in jobs(stage) if not j["api"] for t in (1, 2)
        ])
    elif turn == 2:
        for stage in FINAL:
            for job in jobs(stage):
                folder = RAW / job["session_id"]
                text, selected = prompts(job, (folder / "1.json").read_bytes())
                write(folder / "2.txt", text)
                dump(folder / "selection.json", selected)
    else:
        raise ValueError(turn)


def check_match(dest, name):
    if (dest / name).read_bytes() != (ROOT / name).read_bytes():
        raise ValueError(f"Different regenerated material: {name}")


def main():
    cache = local_only()
    check()
    before = validate(ANCHORS / "before-stimuli.sha256")
    sealed = validate(ANCHORS / "before-run.sha256")
    plans = {n for n in sealed if n.startswith("registration/") and n.endswith(".jsonl") and n not in before}
    ids = {j["session_id"] for stage in FINAL for j in jobs(stage)}
    if len(ids) != 147 or len(plans) != 26:
        raise ValueError("Unexpected release layout")
    with TemporaryDirectory(prefix="cn3-replan-") as scratch:
        dest = Path(scratch) / "experiments" / "continuum3_external" / "replan"
        for name in sorted(set(before) | INPUTS):
            if name.startswith(("registration/", "corpus/", "src/")):
                write(dest / name, (ROOT / name).read_bytes())
        write(dest / "regenerate.py", Path(__file__).read_bytes())
        env = os.environ.copy()
        env.pop("OPENAI_API_KEY", None)
        env["TIKTOKEN_CACHE_DIR"] = cache

        def run(turn):
            subprocess.run([sys.executable, "-B", "-X", "utf8", "-c",
                            f"from regenerate import generate; generate({turn})"],
                           cwd=dest, env=env, check=True)

        run(1)
        for name in sorted(plans):
            check_match(dest, name)
        for sid in sorted(ids):
            for name in ("1.txt", "plan.json"):
                check_match(dest, f"raw/readers/{sid}/{name}")
        # Первый ответ разрешён только после полной сверки первого предъявления.
        for sid in sorted(ids):
            name = f"raw/readers/{sid}/1.json"
            write(dest / name, (ROOT / name).read_bytes())
        run(2)
        for sid in sorted(ids):
            for name in ("2.txt", "selection.json"):
                check_match(dest, f"raw/readers/{sid}/{name}")
        print(f"PASS: {len(plans)} scheduling files; {len(ids)} plans and selections;"
              f" {2 * len(ids)} prompts byte-identical. No held-out keys or second responses supplied.")


if __name__ == "__main__":
    main()
