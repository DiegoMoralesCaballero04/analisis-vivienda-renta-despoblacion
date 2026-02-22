import os, sys, csv
import requests
from .common import get_mongo, base_doc

csv.field_size_limit(sys.maxsize)

RAW_COLLECTION = os.getenv("RAW_COLLECTION", "raw_mapa_sanitari")  
OUT_COLLECTION = os.getenv("MAPA_OUT_COLLECTION", "raw_mapa_sanitari_relacion_depzonamuni")
DATASET = os.getenv("MAPA_DATASET", "mapa_sanitari_relacion_depzonamuni")
CSV_URL_OVERRIDE = os.getenv("MAPA_SANITARI_CSV_URL", "").strip()

def _pick_csv_url(db) -> str:
    if CSV_URL_OVERRIDE:
        return CSV_URL_OVERRIDE

    doc = db[RAW_COLLECTION].find_one(
        {"resources": {"$exists": True, "$ne": []}},
        sort=[("ingested_at", -1)]
    )
    if not doc:
        raise RuntimeError(f"No hay documentos en {RAW_COLLECTION} con resources.")

    for r in (doc.get("resources") or []):
        fmt = (r.get("format") or "").strip().lower()
        url = (r.get("url") or "")
        if fmt == "csv" or "outputformat=csv" in url.lower() or "outputFormat=csv".lower() in url.lower():
            return url

    raise RuntimeError("No encuentro URL CSV en raw_mapa_sanitari.resources")

def fetch_csv(url: str):
    r = requests.get(url, timeout=180)
    r.raise_for_status()

    # fuerza UTF-8 con BOM (evita ï»¿) y evita 'BÃ¡sica'
    text = r.content.decode("utf-8-sig", errors="replace")

    reader = csv.DictReader(text.splitlines(), delimiter=";")
    rows = list(reader)
    fields = reader.fieldnames or []
    return rows, fields

def main():
    db = get_mongo()
    out = db[OUT_COLLECTION]

    csv_url = _pick_csv_url(db)
    rows, fields = fetch_csv(csv_url)

    print("MapaSanitari CSV URL:", csv_url)
    print("Campos CSV:", fields)
    print("Rows:", len(rows))

    inserted = 0
    updated = 0

    for row in rows:
        dep = (row.get("Departamento Salud") or "").strip()
        zbs = (row.get("Zona Básica Salud") or "").strip()
        prov = (row.get("Provincia") or "").strip()
        mun = (row.get("Municipio") or "").strip()

        natural_id = "|".join([dep, zbs, prov, mun]).lower()

        doc = base_doc(
            dataset=DATASET,
            source_url=csv_url,
            extra={
                "payload": row,
                "natural_id": natural_id,
            },
        )

        res = out.update_one(
            {"dataset": DATASET, "natural_id": natural_id},
            {"$set": doc},
            upsert=True
        )
        if res.matched_count:
            updated += 1
        else:
            inserted += 1

    print(f"OK MapaSanitari CSV: updated={updated} inserted={inserted} -> {OUT_COLLECTION}")

if __name__ == "__main__":
    main()