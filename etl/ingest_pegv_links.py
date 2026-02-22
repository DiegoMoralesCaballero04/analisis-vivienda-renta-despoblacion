import os
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from .common import get_mongo, base_doc

DATASET = os.getenv("PEGV_DATASET", "pegv_links")
COLLECTION = os.getenv("PEGV_COLLECTION", "raw_pegv_links")
URLS = [u.strip() for u in os.getenv("PEGV_URLS", "https://pegv.gva.es").split(",") if u.strip()]
MAX_PAGES = int(os.getenv("PEGV_MAX_PAGES", "30"))

def _is_interesting(href: str):
    h = href.lower()
    return any(x in h for x in [".csv", ".xlsx", ".xls", "download", "px", "api", "json", "consulta", "bdt"])

def main():
    db = get_mongo()
    col = db[COLLECTION]

    seen = set()
    queue = list(URLS)
    pages = 0
    upserts = 0

    while queue and pages < MAX_PAGES:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        pages += 1

        try:
            r = requests.get(url, timeout=60, headers={"User-Agent": "etl-runner/1.0"})
            r.raise_for_status()
        except Exception:
            continue

        soup = BeautifulSoup(r.text, "lxml")
        links = []
        for a in soup.select("a[href]"):
            href = a.get("href", "").strip()
            if not href:
                continue
            full = urljoin(url, href)
            if _is_interesting(full):
                links.append(full)
            # crawling suave dentro del dominio
            if "pegv.gva.es" in full and full not in seen and len(queue) < 200:
                if re.search(r"/(va|es|ca)/", full) or "pegv.gva.es" in full:
                    queue.append(full)

        doc = base_doc(
            dataset=DATASET,
            source_url=url,
            extra={"found_links": sorted(set(links)), "n_links": len(set(links))},
        )
        col.update_one({"dataset": DATASET, "source_url": url}, {"$set": doc}, upsert=True)
        upserts += 1

    print(f"OK PEGV discover: pages={pages} upserts={upserts} -> {COLLECTION}")

if __name__ == "__main__":
    main()