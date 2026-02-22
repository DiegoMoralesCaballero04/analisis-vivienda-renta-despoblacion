import os
import requests
from .common import get_mongo, base_doc
from .ingest_dadesobertes_ckan import ckan

DATASET = os.getenv("MAPA_SANITARI_DATASET", "mapa_sanitari")
COLLECTION = os.getenv("MAPA_SANITARI_COLLECTION", "raw_mapa_sanitari")
QUERY = os.getenv("MAPA_SANITARI_QUERY", os.getenv("MAPA_SANITARI_QUERY", "mapa sanitari OR mapa sanitario"))

def _downloadable_resources(pkg: dict):
    out = []
    for r in (pkg.get("resources") or []):
        url = (r.get("url") or "").strip()
        fmt = (r.get("format") or "").strip().lower()
        if not url:
            continue
        if fmt in {"csv", "xlsx", "json", "geojson", "shp", "zip", "wfs", "api"}:
            out.append({"name": r.get("name"), "format": fmt, "url": url, "id": r.get("id")})
        else:
            out.append({"name": r.get("name"), "format": fmt, "url": url, "id": r.get("id")})
    return out

def main():
    db = get_mongo()
    col = db[COLLECTION]

    api_url, result = ckan("package_search", q=QUERY, rows=20, start=0)
    pkgs = result.get("results", []) or []
    print(f"MapaSanitari CKAN api_url={api_url} rows={len(pkgs)} query={QUERY}")

    upserts = 0
    for p in pkgs:
        _, pkg = ckan("package_show", id=p["id"])
        doc = base_doc(
            dataset=DATASET,
            source_url=api_url,
            extra={
                "pkg": pkg,
                "resources": _downloadable_resources(pkg),
                "query": QUERY,
                "natural_id": pkg.get("id") or pkg.get("name"),
            },
        )
        col.update_one(
            {"dataset": DATASET, "natural_id": doc["natural_id"]},
            {"$set": doc},
            upsert=True,
        )
        upserts += 1

    print(f"OK Mapa Sanitari (via CKAN): {upserts} upserts -> {COLLECTION}")

if __name__ == "__main__":
    main()