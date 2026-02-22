# -*- coding: utf-8 -*-

import os
import re
from pymongo import MongoClient, UpdateOne


def _mongo():
    uri = os.getenv("MONGO_URI", "mongodb://root:root@mongo:27017/admin")
    dbname = os.getenv("MONGO_DB", "principal")
    return MongoClient(uri)[dbname]


def _pick_wkt(doc):
    payload = doc.get("payload") or {}
    for k in ("WKT", "wkt", "geom_wkt", "the_geom", "geometry_wkt", "geom"):
        v = payload.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()

    for k in ("wkt", "geom_wkt", "the_geom", "geometry_wkt", "geom", "WKT"):
        v = doc.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()

    props = doc.get("properties") or {}
    for k in ("wkt", "geom_wkt", "the_geom", "geometry_wkt", "geom", "WKT"):
        v = props.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()

    return None


def _split_top_level(s):
    out, buf, level = [], [], 0
    for ch in s:
        if ch == "(":
            level += 1
        elif ch == ")":
            level -= 1
        if ch == "," and level == 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        out.append("".join(buf))
    return out


def _wkt_to_geojson_min(wkt):
    w = wkt.strip()

    if w.upper().startswith("SRID="):
        parts = w.split(";", 1)
        if len(parts) == 2:
            w = parts[1].strip()

    m = re.match(r"^\s*([A-Z]+)\s*(?:Z|M|ZM)?\s*\((.*)\)\s*$", w, re.S)
    if not m:
        raise ValueError("WKT no reconocido: %r" % (w[:120],))

    gtype = m.group(1).upper()
    body = m.group(2).strip()

    def parse_nums(s):
        pts = []
        for part in s.split(","):
            part = part.strip()
            if not part:
                continue
            nums = [float(x) for x in part.split()]
            if len(nums) >= 2:
                pts.append(nums[:2])
        return pts

    if gtype == "POINT":
        nums = [float(x) for x in body.strip().split()]
        if len(nums) < 2:
            raise ValueError("POINT sin coordenadas válidas")
        return {"type": "Point", "coordinates": nums[:2]}

    if gtype == "LINESTRING":
        coords = parse_nums(body)
        if not coords:
            raise ValueError("LINESTRING vacío")
        return {"type": "LineString", "coordinates": coords}

    if gtype == "POLYGON":
        rings = []
        for ring_txt in _split_top_level(body):
            ring_txt = ring_txt.strip()
            if ring_txt.startswith("(") and ring_txt.endswith(")"):
                ring_txt = ring_txt[1:-1]
            coords = parse_nums(ring_txt)
            if coords:
                rings.append(coords)
        if not rings:
            raise ValueError("POLYGON sin anillos")
        return {"type": "Polygon", "coordinates": rings}

    if gtype == "MULTIPOLYGON":
        polys = []
        for poly_txt in _split_top_level(body):
            poly_txt = poly_txt.strip()
            if poly_txt.startswith("(") and poly_txt.endswith(")"):
                poly_txt = poly_txt[1:-1]

            rings = []
            for ring_txt in _split_top_level(poly_txt):
                ring_txt = ring_txt.strip()
                if ring_txt.startswith("(") and ring_txt.endswith(")"):
                    ring_txt = ring_txt[1:-1]
                coords = parse_nums(ring_txt)
                if coords:
                    rings.append(coords)

            if rings:
                polys.append(rings)

        if not polys:
            raise ValueError("MULTIPOLYGON vacío")
        return {"type": "MultiPolygon", "coordinates": polys}

    raise ValueError("Tipo WKT no soportado: %s" % gtype)


def _zfill5(x):
    if x is None:
        return None
    s = str(x).strip()
    if not s:
        return None
    s = re.sub(r"\D", "", s)
    if not s:
        return None
    return s.zfill(5)[-5:]


def _ensure_unique_index(col, keys, name):
    """
    Crea índice unique. Si ya existe con mismo nombre pero distinto spec (p.ej. unique=False),
    lo borra y lo recrea. Si existe y ya es unique, no hace nada.
    """
    info = col.index_information()
    if name in info:
        existing = info[name]
        existing_keys = existing.get("key")
        existing_unique = bool(existing.get("unique", False))
        # keys es lista de tuplas, existing_keys suele venir igual
        if existing_keys == keys and existing_unique:
            return  # ya está perfecto
        # mismo nombre pero no coincide (tu caso): lo borro
        col.drop_index(name)

    # crea con nombre explícito para evitar autogenerados conflictivos
    col.create_index(keys, name=name, unique=True)


def main():
    db = _mongo()
    src = db["raw_wfs"]
    dst = db["geo_municipios_cv"]

    ops = []
    n_in = 0
    n_ok = 0
    n_bad_wkt = 0
    n_no_wkt = 0

    for d in src.find({}, no_cursor_timeout=True):
        n_in += 1

        wkt = _pick_wkt(d)
        if not wkt:
            n_no_wkt += 1
            continue

        try:
            geo = _wkt_to_geojson_min(wkt)
        except Exception:
            n_bad_wkt += 1
            continue

        payload = d.get("payload") or {}
        props = d.get("properties") or {}

        cod = (
            payload.get("cod_ine_mun") or payload.get("cod_muni") or payload.get("codigo") or payload.get("codi")
            or props.get("cod_ine_mun") or props.get("cod_muni") or props.get("codigo") or props.get("codi")
            or d.get("cod_ine_mun") or d.get("cod_muni") or d.get("codigo") or d.get("codi")
        )
        nom = (
            payload.get("nom_mun") or payload.get("nom_mun_val") or payload.get("nom_mun_cas") or payload.get("noms_mun")
            or props.get("nom_mun") or props.get("nom_mun_val") or props.get("nom_mun_cas") or props.get("noms_mun")
            or props.get("municipi") or props.get("municipio") or props.get("nombre") or props.get("nom")
            or d.get("municipi") or d.get("municipio") or d.get("nombre") or d.get("nom")
        )

        cod = _zfill5(cod)
        nom = (str(nom).strip() if nom is not None else None) or None

        props_out = payload or props or {}
        props_out = dict(props_out)
        if cod:
            props_out.setdefault("cod_ine_mun", cod)
        if nom:
            props_out.setdefault("nom_mun", nom)

        doc_out = {
            "cod_muni": cod,
            "cod_ine": cod,
            "nombre": nom,
            "properties": props_out,
            "geometry": geo,
            "src_id": d.get("_id"),
        }

        key = {"cod_muni": cod} if cod else {"src_id": d.get("_id")}
        ops.append(UpdateOne(key, {"$set": doc_out}, upsert=True))
        n_ok += 1

        if len(ops) >= 1000:
            dst.bulk_write(ops, ordered=False)
            ops = []

    if ops:
        dst.bulk_write(ops, ordered=False)

    _ensure_unique_index(dst, [("cod_muni", 1)], name="ux_cod_muni")
    _ensure_unique_index(dst, [("cod_ine", 1)], name="ux_cod_ine")

    if os.getenv("ENABLE_2DSPHERE", "").lower() in ("1", "true", "yes"):
        dst.create_index([("geometry", "2dsphere")], name="ix_geometry_2dsphere")

    print(
        "OK transform_wkt_to_geojson: raw_wfs=%s -> geo_municipios_cv=%s (processed=%s no_wkt=%s bad_wkt=%s)"
        % (src.count_documents({}), dst.count_documents({}), n_ok, n_no_wkt, n_bad_wkt)
    )


if __name__ == "__main__":
    main()