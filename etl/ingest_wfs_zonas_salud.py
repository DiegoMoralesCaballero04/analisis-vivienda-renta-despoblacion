# -*- coding: utf-8 -*-

import os
import time
import json
import urllib.parse
import urllib.request
from pymongo import MongoClient, UpdateOne

WFS_URL = os.getenv("WFS_ZONAS_URL", "https://terramapas.icv.gva.es/15_SistemaValencianoSalud")
TYPENAME = os.getenv("WFS_ZONAS_TYPENAME", "MapaSanitario.ZonasBasicas")
DATASET = "zonas_basicas_salud"

def _mongo():
    uri = os.getenv("MONGO_URI", "mongodb://root:root@mongo:27017/admin")
    dbname = os.getenv("MONGO_DB", "principal")
    return MongoClient(uri)[dbname]

def _fetch(params):
    qs = urllib.parse.urlencode(params)
    req = urllib.request.Request(WFS_URL + "?" + qs, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8", "replace"))

def main():
    db = _mongo()
    col = db["raw_wfs_zonas_salud"]
    col.create_index([("dataset", 1), ("natural_id", 1)], unique=True)

    start = 0
    count = int(os.getenv("WFS_PAGE_SIZE", "500"))
    ops = []
    n = 0
    seen_empty = 0

    while True:
        params = {
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typename": TYPENAME,
            "outputFormat": "application/json; subtype=geojson",
            "count": count,
            "startIndex": start,
        }

        data = _fetch(params)
        feats = data.get("features") or []

        if not feats:
            seen_empty += 1
            if seen_empty >= 1:
                break

        for f in feats:
            props = (f.get("properties") or {})
            zid = props.get("zona_key") or props.get("id") or ("%s:%s" % (start, n))

            doc = {
                "dataset": DATASET,
                "typename": TYPENAME,
                "fetched_at": time.time(),
                "outputFormat": params["outputFormat"],
                "payload": f,
                "natural_id": str(zid),
            }

            ops.append(UpdateOne(
                {"dataset": DATASET, "natural_id": doc["natural_id"]},
                {"$set": doc},
                upsert=True
            ))
            n += 1

        if len(ops) >= 1000:
            col.bulk_write(ops, ordered=False)
            ops = []

        start += count

    if ops:
        col.bulk_write(ops, ordered=False)

    total = col.count_documents({"dataset": DATASET})
    print("OK ingest_wfs_zonas_salud -> %s docs (dataset=%s)" % (total, DATASET))

if __name__ == "__main__":
    main()