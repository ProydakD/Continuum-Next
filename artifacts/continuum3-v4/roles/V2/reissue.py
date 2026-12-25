"""Минимальный случай IV: возраст сверки и возраст записи — разные вещи."""
from pathlib import Path
import sys

assert len(sys.argv) == 2
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import ROOT, line, save
from experiments.continuum3_v4.adaptation_controls import _pay, _release, _task
from experiments.continuum3_v4.memory import Memory


def attempt(mode, case):
    path = ROOT / "reissue" / mode / case
    old_key = "audit.0.4"
    payments = []
    with Memory(path, mode) as m:
        # Реальное измерение открытого стенда с обязательной сверкой.
        _pay(m, payments, _task(0, 4), 0, 0, [0])
        old = m.record(old_key)
        ban = m.put("ban.0.0", {"reason": "requires new audit"}, kind="constraint")
    with Memory(path, mode) as m:
        key = old_key
        if case in ("same-key", "new-key"):
            if case == "new-key":
                key = "audit.0.4-copy"
            m.put(key, old["value"], metadata=old["metadata"])
        elif case == "new-audit":
            _pay(m, payments, _task(0, 8), 0, 0, [])
            key = "audit.0.8"
        else:
            assert case == "unchanged"
        evidence = m.record(key)
    with Memory(path, mode) as m:
        actual = _release(m, key)
    with Memory(path, mode) as m:
        blocked = m.get("ban.0.0") is not None
        assert blocked == (not actual)
        link = m.record("link")
        assert (link is not None) == actual
        return dict(mode=mode, case=case, observed_release=actual, expected_release=case == "new-audit",
                    blocked_after_restart=blocked, incoming=evidence, pre_ban=old, ban_revision=ban,
                    audit_count=len(payments), dependencies=link["dependencies"] if link else None,
                    strict=m.audit()["strict"])


if __name__ == "__main__":
    folder = ROOT / "reissue"
    folder.mkdir(exist_ok=False)
    results = [attempt(mode, case) for mode in ("RULES", "FULL")
               for case in ("unchanged", "same-key", "new-key", "new-audit")]
    save(folder / "cases.json", results)
    for result in results:
        print(line({k: v for k, v in result.items() if k not in ("incoming", "pre_ban")}))
