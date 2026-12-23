# 070 · Граница полноты SQLite-групп

При явной коллекции проверена согласованность JSON. Для SQLite варианты — сравнить порядок физических строк или проверить неполные группы без сведений об общей длине. Выбираю последнее: окончание текста важно для последующей сверки.

На временном стенде 063 выполнено python -:

    import json, sqlite3
    from contextlib import closing
    from continuum_next.mempalace_import import import_drawers
    for n,declared in [(2,False),(1,False),(2,True),(1,True)]:
        path=t.source.with_name(f"{n}-{declared}.db")
        with closing(sqlite3.connect(path)) as db:
            db.executescript("CREATE TABLE collections(id,name); INSERT INTO collections VALUES(1,'mempalace_drawers'); CREATE TABLE documents(id,collection_id,document,metadata_json);")
            for i in range(n):
                info=dict(wing="demo",parent_drawer_id="group",chunk_index=i)
                if declared:
                    info["chunks"]=2
                db.execute("INSERT INTO documents VALUES (?,1,?,?)",(str(i),"part"+str(i),json.dumps(info)))
            db.commit()
        try:
            report=import_drawers(path,**t.options)
            print(n,declared,report["planned"],report["rows"][0]["origin"]["chunk_ids"],report["source"].get("groups_without_manifest"))
        except ValueError as e:
            print(n,declared,str(e))

Первые три варианта дали по одной planned c chunk_ids соответственно [0,1], [0], [0,1]. Только 1/2 с декларацией вызвал ошибку о несовпадающем числе частей. Во всех успешных случаях отдельного признака отсутствия декларации не было. Это модель sqlite_exact, не реальная выгрузка. Нельзя считать отсутствие декларации доказательством потери.

**Ограничение.** Без chunks и chunk_ids одиночный префикс неотличим от полной группы.
