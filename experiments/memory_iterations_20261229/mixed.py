"""Смешанный журнал, три режима поиска с одной и той же моделью и кэшем."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from .compare import CONDITIONS, record_issues

UNRELATED = (
    "извержения вулканов", "маршрут между островами", "весенняя обрезка яблонь",
    "рецепт грибного супа", "когда цветут тюльпаны", "температура арктического льда",
    "история городской архитектуры", "беговые лыжи", "парусная регата", "какой наполнитель для подушек выбрать",
    "цвет шерсти котёнка", "происхождение комет",
    "компиляция шейдеров", "параллельная сборка ядра", "автоматическое выравнивание абзацев",
    "отрисовка математических формул", "разбор координат спутника", "скорость вращения вентилятора",
    "выделение видеопамяти", "поиск утечки памяти", "таймер обратного отсчёта",
    "миграция с диска", "поддержка клавиатуры", "замена пикселей изображения",
)
TECHNICAL = (
    ("Как подавить эхо в микрофоне?", "How to suppress microphone echo?"),
    ("Как сгладить шум акселерометра?", "How to smooth accelerometer noise?"),
    ("Как вычислить площадь многоугольника?", "How to calculate polygon area?"),
    ("Как определить пересечение отрезков?", "How to detect line segment intersections?"),
    ("Как ускорить построение выпуклой оболочки?", "How to speed up convex hull construction?"),
    ("Как устранить дрожание виртуальной камеры?", "How to eliminate virtual camera jitter?"),
    ("Как моделировать колебания натянутой струны?", "How to simulate vibrating taut strings?"),
    ("Как вычислить кривизну траектории?", "How to calculate path curvature?"),
    ("Как реализовать туман в GLSL?", "How to implement fog in GLSL?"),
    ("Как ускорить свёртку через FFT?", "How to accelerate convolution using FFT?"),
    ("Почему трещит звук в ALSA?", "Why does ALSA audio crackle?"),
    ("Как настроить анизотропную фильтрацию в OpenGL?", "How to enable anisotropic filtering in OpenGL?"),
    ("Как смешивать текстуры в HLSL?", "How to blend textures in HLSL?"),
    ("Как уменьшить задержку звука в JACK?", "How to reduce JACK audio latency?"),
    ("Как векторизовать скалярное произведение через SIMD?", "How to vectorize dot products with SIMD?"),
    ("Как вычислить расстояние до поверхности SDF?", "How to calculate distance to SDF surface?"),
)


def run(root, model):
    encoder = root / "model"
    encoder.mkdir()
    for name in ("model.onnx", "tokenizer.json"):
        copyfile(model / name, encoder / name)
    folder = root / "mix"
    folder.mkdir()
    store = ProjectStore(resolve_project(folder, root / "profile"), actor="study", encoder_dir=encoder)
    sample = Path(__file__).resolve().parents[2] / "examples/search-cases.json"
    titles = {}
    for source, title, note in json.loads(sample.read_bytes())["tasks"]:
        row = store.remember(title, note, source=source, observation="Сверено локально",
                             conditions=CONDITIONS, version="snapshot", project_version="v1")
        titles[title] = row["task_id"]
    targets = record_issues(store, "ruff") | record_issues(store, "pandas")
    index = store.rebuild_index(store.scope)["encoder"]
    print(index)
    before = store.audit(store.scope)
    policy = dict(fingerprint=index["fingerprint"], min_cosine=0.30)
    ru, en = zip(*TECHNICAL)
    queries = (*titles, *targets, *UNRELATED, *ru, *en)
    results = {}
    for mode, settings in (("default", None), ("single", policy),
                           ("split", dict(policy, min_cosine_cyrillic=0.67))):
        if settings:
            (encoder / "retrieval.json").write_text(json.dumps(settings), encoding="utf-8")
        replies = {}
        for query in queries:
            response = store.recall(query, require_match=True, conditions=CONDITIONS, version="v1")
            assert "encoder_warning" not in response
            replies[query] = response["current"]
        results[mode] = replies
        cards = {q: value["matches"] for q, value in replies.items()}
        for name, expected in (("titles", titles), ("paraphrases", targets)):
            hits = sum(any(c["task_id"] == task and c["claims"][0]["action"] == "use"
                           for c in cards[q]) for q, task in expected.items())
            print(mode, name, hits, "/", len(expected))
            if mode == "split":
                assert hits >= (16 if name == "titles" else 19), (name, hits)
        for name, group in (("unrelated", UNRELATED), ("technical_ru", ru), ("technical_en", en)):
            print(mode, name, sum(bool(cards[q]) for q in group), "/", len(group),
                  "cards", sum(len(cards[q]) for q in group))
        if mode == "split":
            assert sum(bool(cards[q]) for q in UNRELATED) <= 6
    for query in (*titles, *UNRELATED, *ru):
        assert results["split"][query] == results["default"][query], query
    for query in (*targets, *en):
        assert results["split"][query] == results["single"][query], query
    assert before == store.audit(store.scope)
    print("Matched reference replies:", len(queries))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder-dir", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        run(Path(work).resolve(), args.encoder_dir)
