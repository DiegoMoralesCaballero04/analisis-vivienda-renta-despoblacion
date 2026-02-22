import os, json, time
from pymongo import MongoClient
import psycopg2
import datetime as dt
from bson import ObjectId
from uuid import UUID

try:
    from shapely.ops import transform as shp_transform
    from pyproj import Transformer
except Exception:
    Transformer = None
    shp_transform = None


MONGO_URI = os.getenv("MONGO_URI")
MONGO_DB = os.getenv("MONGO_DB", "principal")

SRC_COLL = os.getenv("SRC_COLL", "raw_wfs")
DST_COLL = os.getenv("DST_COLL", "geo_municipios_cv")

DATASET = os.getenv("DATASET", "").strip() 
REPROJECT_TO_4326 = os.getenv("REPROJECT_TO_4326", "1").strip() not in ("0", "false", "False", "")

SRC_EPSG = os.getenv("SRC_EPSG", "25830") 


def main():
    mc = MongoClient(MONGO_URI)
    db = mc[MONGO_DB]

    src = db[SRC_COLL]
    dst = db[DST_COLL]

    q = {}
    if DATASET:
        q["dataset"] = DATASET

    proj = None
    if REPROJECT_TO_4326 and Transformer is not None and shp_transform is not None:
        proj = Transformer.from_crs(f"EPSG:{SRC_EPSG}", "EPSG:4326", always_xy=True).transform

    cursor = src.find(q, {"_id": 1, "dataset": 1, "natural_id": 1, "payload": 1, "ingested_at": 1, "fetched_at": 1})

    ops = []
    n_in = 0
    n_ok = 0
    n_skip = 0

    for doc in cursor:
        n_in += 1

        payload = doc.get("payload") or {}
        wkt_txt = payload.get("WKT")  

        if not wkt_txt or not isinstance(wkt_txt, (str, unicode)) if "unicode" in globals() else not isinstance(wkt_txt, str):
            n_skip += 1
            continue

        try:
            geom = shapely_wkt.loads(wkt_txt)
            geom_geojson = mapping(geom)

            out = {
                "source": "raw_wfs",
                "dataset": doc.get("dataset"),
                "natural_id": doc.get("natural_id"),
                "properties": {k: v for k, v in payload.items() if k != "WKT"},
                "geometry": geom_geojson,
                "ingested_at": doc.get("ingested_at"),
                "fetched_at": doc.get("fetched_at"),
                "updated_at": dt.datetime.utcnow(),
            }

            if proj is not None:
                geom_4326 = shp_transform(proj, geom)
                out["geometry_4326"] = mapping(geom_4326)

            key = {"dataset": out.get("dataset"), "natural_id": out.get("natural_id")}
            if not key["natural_id"]:
                key = {"_id": doc["_id"]}

            ops.append(UpdateOne(key, {"$set": out}, upsert=True))
            n_ok += 1

        except Exception:
            n_skip += 1

        if len(ops) >= 500:
            dst.bulk_write(ops, ordered=False)
            ops = []

    if ops:
        dst.bulk_write(ops, ordered=False)

    print("OK transform_wkt_to_geojson:", "raw_wfs=%s" % n_in, "->", "%s=%s" % (DST_COLL, n_ok), "skipped=%s" % n_skip)


if __name__ == "__main__":
    main()