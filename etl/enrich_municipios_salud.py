# -*- coding: utf-8 -*-

import os
from pymongo import MongoClient, UpdateOne

def _mongo():
    uri = os.getenv("MONGO_URI", "mongodb://root:root@mongo:27017/admin")
    dbname = os.getenv("MONGO_DB", "principal")
    return MongoClient(uri)[dbname]

def _bbox_from_geom(geom):
    # geom: GeoJSON dict
    t = (geom or {}).get("type")
    coords = (geom or {}).get("coordinates")
    if not t or coords is None:
        return None

    xs = []
    ys = []

    def add_pt(pt):
        if not pt or len(pt) < 2:
            return
        xs.append(float(pt[0]))
        ys.append(float(pt[1]))

    def walk(obj):
        if isinstance(obj, (list, tuple)):
            if obj and isinstance(obj[0], (int, float)) and len(obj) >= 2:
                add_pt(obj)
            else:
                for it in obj:
                    walk(it)

    walk(coords)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))

def _bbox_intersects(a, b):
    # (minx, miny, maxx, maxy)
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])

def main():
    db = _mongo()

    mun_col = db["geo_municipios_cv"]
    zcol = db["raw_wfs_zonas_salud"]
    out = db["municipios_enriched"]

    zonas = []
    for z in zcol.find({"dataset": "zonas_basicas_salud"}, {"payload": 1}):
        f = (z.get("payload") or {})
        props = (f.get("properties") or {})
        geom = (f.get("geometry") or {})
        bb = _bbox_from_geom(geom)
        if not bb:
            continue
        zonas.append({
            "bbox": bb,
            "dep": (props.get("cod_departamento") or props.get("nom_departamento") or ""),
            "zona": (props.get("zona_key") or props.get("id") or props.get("nombre") or ""),
        })

    print("Zonas cargadas:", len(zonas))

    ops = []
    n = 0
    for m in mun_col.find({}, {"cod_muni": 1, "nombre": 1, "geometry": 1}):
        cod = (m.get("cod_muni") or "").strip()
        if not cod:
            continue

        bbm = _bbox_from_geom(m.get("geometry"))
        if not bbm:
            continue

        deps = set()
        zcount = 0

        for z in zonas:
            if _bbox_intersects(bbm, z["bbox"]):
                zcount += 1
                if z["dep"]:
                    deps.add(z["dep"])

        doc = {
            "cod_ine": cod,
            "municipio": m.get("nombre"),
            "zonas_basicas": int(zcount),
            "departamentos_salud": int(len(deps)),
        }

        ops.append(UpdateOne({"cod_ine": cod}, {"$set": doc}, upsert=True))
        n += 1

        if len(ops) >= 1000:
            out.bulk_write(ops, ordered=False)
            ops = []

    if ops:
        out.bulk_write(ops, ordered=False)

    out.create_index([("cod_ine", 1)], unique=True)
    print("OK enrich_municipios_salud -> municipios_enriched:", out.count_documents({}))

if __name__ == "__main__":
    main()