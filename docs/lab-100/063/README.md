# 063 · Фрагмент по нескольким словам

Сквозной тест подтверждает адреса, но позиция вычисляется по полной подстроке. Можно менять сам поиск или изолировать промах превью. Выбираю измерить долю видимых слов для изменённого порядка, пунктуации и разделителей без изменения рангов.

Опыт через python - (из корня добавить tests в sys.path, затем вызвать следующий код):

    from test_archive_roundtrip import ArchiveRoundtrip
    t = ArchiveRoundtrip()
    t.setUp()
    t.publish(dict(content="начало "*160+"quartz, walnut"))
    for q in ("quartz, walnut","quartz walnut","walnut quartz","quartz	walnut","walnut"):
        hits=t.archive.search("demo", q, mode="lexical")["matches"]
        print(repr(q),len(hits),[(m["preview_offset"],"walnut" in m["preview"][:360]) for m in hits])
    t.doCleanups()

Каждая строка дала одно попадание; смещения 1020, 0, 0, 0, 1028. Три нелитеральных варианта показывали начало без обоих слов. Это одна синтетическая запись, а не оценка качества ранжирования.

**Ограничение.** Пять попаданий, только два превью с walnut в первых 360 знаках.
