import os, re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from .common import get_mongo, base_doc

SEED_URLS = [u.strip() for u in os.getenv("BDB_URLS", "").split(",") if u.strip()]
COLLECTION = os.getenv("COLLECTION", "raw_bdb_links")
DATASET = os.getenv("DATASET", "bdb_links")

S = requests.Session()
S.headers.update({"User-Agent": "etl-runner/1.0"})

def main():
    if not SEED_URLS:
        raise RuntimeError("Define BDB_URLS con URLs concretas (separadas por coma)")

    db = get_mongo()
    col = db[COLLECTION]

    for u in SEED_URLS:
        r = S.get(u, timeout=60)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "lxml")
        links = []
        for a in soup.select("a[href]"):
            full = urljoin(u, a["href"])
            links.append({"url": full, "text": a.get_text(' ', strip=True)})
        col.update_one(
            {"dataset": DATASET, "source_url": u},
            {"$set": base_doc(DATASET, u, {"links": links})},
            upsert=True
        )
        print(f"BDB {u} -> {len(links)} links")

    print(f"OK BDB links -> {COLLECTION}")

if __name__ == "__main__":
    main()