# 072 · Повтор переноса после восстановления хвоста

Счётчик 071 даёт сигнал, но не описывает последствия исправления исходной копии после импорта. Можно проверить ещё один формат выгрузки либо воспроизвести повтор с исправленным текстом того же ID. Выбираю повтор: важно исключить ложное впечатление, что архив обновился.

На временном стенде 063 выполнено python -:

    import json, sqlite3
    from contextlib import closing
    from continuum_next.mempalace_import import import_drawers
    for n,declared in [(1,False),(2,True)]:
        path=t.source.with_name(f"{n}-{declared}.db")
        with closing(sqlite3.connect(path)) as db:
            db.executescript("CREATE TABLE collections(id,name); INSERT INTO collections VALUES(1,'mempalace_drawers'); CREATE TABLE documents(id,collection_id,document,metadata_json);")
            for i in range(n):
                info=dict(wing="demo",parent_drawer_id="group",chunk_index=i)
                if declared:
                    info["chunks"]=2
                db.execute("INSERT INTO documents VALUES (?,1,?,?)",(str(i),"part"+str(i),json.dumps(info)))
            db.commit()
        preview=import_drawers(path,**t.options)
        report=import_drawers(path,apply=True,expected_sha256=preview["sha256"],**t.options)
        print(n,report["imported"],report["rejected"],report["rows"][0].get("reason"))
        if n==1:
            anchor=report["audit"]["anchor"]
        else:
            print("anchor unchanged",anchor==report["audit"]["anchor"])
            fresh=import_drawers(path,apply=True,**(t.options|{"target":path.with_name("fresh.db")}))
            print("new target",fresh["imported"],fresh["rows"][0]["origin"]["chunk_ids"])

Первый apply: imported=1, rejected=0. Второй по новому SHA: imported=0, rejected=1, id_conflict; anchor unchanged True. В отдельной базе imported=1 и chunk_ids=[0,1]. При восстановлении нужна новая цель и сверка, не автоматическая подмена оригинала. Отдельный файл не привязывает архив к профилю.

**Подтверждено.** В прежнем архиве id_conflict и неизменный якорь, в отдельном приняты обе части.
