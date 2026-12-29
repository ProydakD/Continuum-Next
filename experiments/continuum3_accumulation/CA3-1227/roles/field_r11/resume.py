"""After preserved infrastructure errors, continue only the next unattempted row."""
from bench import entries, local_image_id, run_one, verify_lock
from common import HERE, read, sha

if __name__ == "__main__":
    verify_lock()
    cursor = HERE/"receipts/api"
    notes = read(HERE/"lock-api.json")
    assert all(sha((HERE/p).read_bytes()) == v for p,v in notes["source"].items())
    image_id = local_image_id()
    assert image_id == read(cursor/"environment.json")["id"]
    for entry in entries():
        path = cursor / "trial" / f"{entry['rank']:03}.json"
        if path.exists():
            assert read(path)["summary"]["rank"] == entry["rank"]
            continue
        run_one(entry, image_id, False, "api")
