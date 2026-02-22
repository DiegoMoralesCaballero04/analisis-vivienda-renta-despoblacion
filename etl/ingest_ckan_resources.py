import os
import time
import requests

from .common import get_mongo, base_doc
from .ingest_dadesobertes_ckan import ckan

COL_PACKAGES = os.getenv("CKAN_PACKAGES_COLLECTION", "raw_ckan_packages")
COL_RESOURCES = os.getenv("CKAN_RESOURCES_COLLECTION", "raw_ckan_resources")
DATASET = os.getenv("CKAN_RESOURCES_DATASET", "ckan_resources")

SLEEP = float(os.getenv("CKAN_SLEEP", "0.2"))

def main():
    db = get_mongo()
    colp = db[COL_PACKAGES]
    colr = db[COL_RESOURCES]

    pkgs = list(colp.find({}, {"payload.id": 1, "payload.name": 1, "payload.title": 1}))
    if not pkgs:
        print(f"No hay paquetes en {COL_PACKAGES}. Ejecuta antes ingest_dadesobertes_ckan.")
        return

    upserts = 0
    for p in pkgs:
        payload = p.get("payload") or {}
        pkg_id = payload.get("id")
        if not pkg_id:
            continue

        api_url, pkg = ckan("package_show", id=pkg_id)

        resources = pkg.get("resources", []) or []
        doc = base_doc(
            dataset=DATASET,
            source_url=api_url,
            extra={
                "pkg": {
                    "id": pkg.get("id"),
                    "name": pkg.get("name"),
                    "title": pkg.get("title"),
                },
                "resources": [
                    {
                        "id": r.get("id"),
                        "name": r.get("name"),
                        "format": (r.get("format") or "").lower(),
                        "url": r.get("url"),
                        "mimetype": r.get("mimetype"),
                    }
                    for r in resources
                ],
            },
        )

        colr.update_one(
            {"dataset": DATASET, "pkg.id": pkg.get("id")},
            {"$set": doc},
            upsert=True,
        )
        upserts += 1
        time.sleep(SLEEP)

    print(f"OK CKAN resources: {upserts} upserts -> {COL_RESOURCES}")

if __name__ == "__main__":
    main()