import os
import hashlib
import requests
from .common import get_mongo, base_doc

COLLECTION = os.getenv("COLLECTION", "raw_bdb")
DATASET = os.getenv("DATASET", "bdb_raw")
BDB_URLS = [u.strip() for u in os.getenv("BDB_URLS", "").split(",") if u.strip()]

def main():
    if not BDB_URLS:
        print("BDB: BDB_URLS vacío -> skip")
        return

    db = get_mongo()
    col = db[COLLECTION]

    upserts = 0
    for url in BDB_URLS:
        r = requests.get(url, timeout=90, headers={"User-Agent": "etl-runner/1.0"})
        r.raise_for_status()

        hid = hashlib.sha1(url.encode("utf-8")).hexdigest()
        doc = base_doc(
            dataset=DATASET,
            source_url=url,
            extra={"status": r.status_code, "content_type": r.headers.get("Content-Type", "")}
        )

        col.update_one(
            {"dataset": DATASET, "url_hash": hid},
            {"$set": {**doc, "url_hash": hid}},
            upsert=True
        )
        upserts += 1

    print(f"OK BDB raw: {upserts} upserts -> {COLLECTION}")

if __name__ == "__main__":
    main()