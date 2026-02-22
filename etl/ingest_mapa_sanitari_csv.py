import os, sys, csv
import requests
from .common import get_mongo, base_doc

csv.field_size_limit(sys.maxsize)

CSV_URL = os.getenv("MAPA_SANITARI_CSV_URL", "").strip()
OUT_COLLECTION = os.getenv("MAPA_OUT_COLLECTION", "raw_mapa_sanitari_relacion_depzonamuni")
DATASET = os.getenv("MAPA_DATASET", "mapa_sanitari_relacion_depzonamuni")

if not CSV_URL:
    raise RuntimeError("Falta MAPA_SANITARI_CSV_URL")

def main():
    db = get_mongo()
    out = db[OUT_COLLECTION]

    r = requests.get(CSV_URL, timeout=180)
    r.raise_for_status()

    text = r.content.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(text.splitlines(), delimiter=";")
    rows = list(reader)
    fields = reader.fieldnames or []

    print("MapaSanitari CSV URL:", CSV_URL)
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
            source_url=CSV_URL,
            extra={"payload": row, "natural_id": natural_id},
        )

        res = out.update_one(
            {"dataset": DATASET, "natural_id": natural_id},
            {"$set": doc},
            upsert=True,
        )
        if res.matched_count:
            updated += 1
        else:
            inserted += 1

    print(f"OK MapaSanitari CSV: updated={updated} inserted={inserted} -> {OUT_COLLECTION}")

if __name__ == "__main__":
    main()