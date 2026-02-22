import os, re, json
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from .common import get_mongo, base_doc

PEGV_BASE = os.getenv("PEGV_BASE", "https://pegv.gva.es")
SEED_URLS = [u.strip() for u in os.getenv("PEGV_URLS", "").split(",") if u.strip()]
COLLECTION = os.getenv("COLLECTION", "raw_pegv_links")
DATASET = os.getenv("DATASET", "pegv_download_links")

S = requests.Session()
S.headers.update({"User-Agent": "etl-runner/1.0"})

DOWNLOAD_RE = re.compile(r"\b(csv|xlsx|xls|json)\b", re.I)

def extract_download_links(page_url: str):
    r = S.get(page_url, timeout=60)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "lxml")
    out = []
    for a in soup.select("a[href]"):
        href = a.get("href")
        if not href:
            continue
        full = urljoin(page_url, href)
        text = (a.get_text(" ", strip=True) or "").lower()
        path = urlparse(full).path.lower()
        if DOWNLOAD_RE.search(text) or DOWNLOAD_RE.search(path):
            out.append({"url": full, "text": a.get_text(" ", strip=True)})
    return out

def main():
    if not SEED_URLS:
        raise RuntimeError("Define PEGV_URLS con URLs concretas (separadas por coma) a páginas/tablas del PEGV")

    db = get_mongo()
    col = db[COLLECTION]

    upserts = 0
    for u in SEED_URLS:
        links = extract_download_links(u)
        doc = base_doc(
            dataset=DATASET,
            source_url=u,
            extra={"downloads": links}
        )
        col.update_one(
            {"dataset": DATASET, "source_url": u},
            {"$set": doc},
            upsert=True
        )
        upserts += 1
        print(f"PEGV {u} -> {len(links)} download links")

    print(f"OK PEGV scrape: {upserts} pages -> {COLLECTION}")

if __name__ == "__main__":
    main()