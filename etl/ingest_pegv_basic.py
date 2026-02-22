import os
import hashlib
import requests
from .common import get_mongo, base_doc

COLLECTION = os.getenv("COLLECTION", "raw_pegv")
DATASET = os.getenv("DATASET", "pegv_raw")
PEGV_URLS = [u.strip() for u in os.getenv("PEGV_URLS", "").split(",") if u.strip()]

def main():
    if not PEGV_URLS:
        print("PEGV: PEGV_URLS vacío -> skip")
        return

    db = get_mongo()
    col = db[COLLECTION]

    upserts = 0
    for url in PEGV_URLS:
        r = requests.get(url, timeout=90, headers={"User-Agent": "etl-runner/1.0"})
        r.raise_for_status()

        content_type = r.headers.get("Content-Type", "")
        body = r.content

        hid = hashlib.sha1(url.encode("utf-8")).hexdigest()
        doc = base_doc(
            dataset=DATASET,
            source_url=url,
            extra={
                "content_type": content_type,
                "size": len(body),
                "body_b64": body[:0].hex(),  
            }
        )

        col.update_one(
            {"dataset": DATASET, "url_hash": hid},
            {"$set": {**doc, "url_hash": hid}},
            upsert=True
        )
        upserts += 1

    print(f"OK PEGV raw: {upserts} upserts -> {COLLECTION}")

if __name__ == "__main__":
    main()