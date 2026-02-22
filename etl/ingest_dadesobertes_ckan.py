import os
import time
import requests
from urllib.parse import urlencode

from .common import get_mongo, base_doc

BASE = os.getenv("CKAN_BASE", "https://dadesobertes.gva.es").rstrip("/")
SITE = os.getenv("CKAN_SITE", "/va").strip()  
if SITE and not SITE.startswith("/"):
    SITE = "/" + SITE
SITE = SITE.rstrip("/")

QUERY = os.getenv("CKAN_QUERY", "municipi OR municipio OR renta OR población OR vivienda")
DATASET = os.getenv("CKAN_DATASET", "dadesobertes_ckan_search")
COLLECTION = os.getenv("CKAN_COLLECTION", "raw_ckan_packages")
ROWS = int(os.getenv("CKAN_ROWS", "50"))
MAX_PAGES = int(os.getenv("CKAN_MAX_PAGES", "10"))
SLEEP = float(os.getenv("CKAN_SLEEP", "0.2"))

HEADERS = {"User-Agent": "etl-runner/1.0 (+requests)"}


def _candidate_api_prefixes(base: str, site: str):
    base = base.rstrip("/")
    prefixes = []

    if base.endswith("/va") or base.endswith("/ca") or base.endswith("/es"):
        prefixes.append(base + "/api/3/action")
        prefixes.append(base.rsplit("/", 1)[0] + "/api/3/action")
        prefixes.append(base.rsplit("/", 1)[0] + "/va/api/3/action")
    else:
        # Preferimos SITE si viene, si no /va por defecto
        if site:
            prefixes.append(base + site + "/api/3/action")
        prefixes.append(base + "/va/api/3/action")
        prefixes.append(base + "/api/3/action")

    # quita duplicados manteniendo orden
    out = []
    for p in prefixes:
        if p not in out:
            out.append(p)
    return out


def ckan(action: str, **params):
    last_err = None
    for api_prefix in _candidate_api_prefixes(BASE, SITE):
        url = f"{api_prefix}/{action}?{urlencode(params)}"
        try:
            r = requests.get(url, timeout=60, headers=HEADERS)
            if r.status_code == 404:
                last_err = f"404 en {url}"
                continue
            r.raise_for_status()
            data = r.json()
            if not data.get("success", False):
                raise RuntimeError(f"CKAN success=false en {url}: {data}")
            return url, data["result"]
        except Exception as e:
            last_err = f"{type(e).__name__}: {e} ({url})"
            continue

    raise RuntimeError(f"CKAN falló. Último error: {last_err}")


def main():
    db = get_mongo()
    col = db[COLLECTION]

    inserted = 0
    matched_updates = 0

    start = 0
    for page in range(MAX_PAGES):
        api_url, result = ckan("package_search", q=QUERY, rows=ROWS, start=start)
        count = result.get("count", 0)
        results = result.get("results", []) or []

        if page == 0:
            print(f"CKAN OK api_url={api_url}")
            print(f"CKAN count={count} rows_page={len(results)} query={QUERY}")

        if not results:
            break

        for pkg in results:
            natural_id = pkg.get("id") or pkg.get("name")
            doc = base_doc(
                dataset=DATASET,
                source_url=api_url,
                extra={
                    "payload": pkg,
                    "query": QUERY,
                    "start": start,
                    "natural_id": natural_id,
                    "ckan_base": BASE,
                    "ckan_site": SITE,
                },
            )
            res = col.update_one(
                {"dataset": DATASET, "natural_id": natural_id},
                {"$set": doc},
                upsert=True,
            )
            if res.matched_count:
                matched_updates += 1
            else:
                inserted += 1

        start += ROWS
        time.sleep(SLEEP)

    print(f"OK CKAN: matched_updates={matched_updates} inserted={inserted} -> {COLLECTION}")


if __name__ == "__main__":
    main()