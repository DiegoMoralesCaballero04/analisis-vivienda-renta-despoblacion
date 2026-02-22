import os
import sys
import csv
import requests
from datetime import datetime, timezone

from .common import get_mongo, base_doc

csv.field_size_limit(sys.maxsize)

WFS_URL = os.getenv("WFS_URL", "").strip()
TYPENAME = os.getenv("WFS_TYPENAME", "").strip()
LIMIT = int(os.getenv("WFS_LIMIT", "5000"))
START = int(os.getenv("WFS_START", "0"))

DATASET = os.getenv("DATASET", "municipios_cv")
COLLECTION = os.getenv("COLLECTION", "raw_wfs")

def _build_url():
    if not WFS_URL or not TYPENAME:
        raise RuntimeError("Faltan WFS_URL o WFS_TYPENAME en env")

    base = WFS_URL.rstrip("/")
    params = {
        "service": "WFS",
        "request": "GetFeature",
        "version": "2.0.0",
        "typeNames": TYPENAME,
        "outputFormat": "csv",
        "count": str(LIMIT),
        "startIndex": str(START),
    }
    qs = "&".join([f"{k}={requests.utils.quote(str(v))}" for k, v in params.items()])
    return f"{base}?{qs}"

def main():
    url = _build_url()
    r = requests.get(url, timeout=240, headers={"User-Agent": "etl-runner/1.0"})
    r.raise_for_status()

    text = r.content.decode("utf-8-sig", errors="replace")

    # autodetect separador
    head = text.splitlines()[0] if text else ""
    delim = ";" if head.count(";") >= head.count(",") else ","

    reader = csv.DictReader(text.splitlines(), delimiter=delim)
    rows = list(reader)

    db = get_mongo()
    col = db[COLLECTION]
    col.create_index([("dataset", 1), ("natural_id", 1)], unique=True)

    upserts = 0
    for row in rows:
        # Intenta coger cod_ine / cod_ine_mun / INE
        cod = (row.get("cod_ine") or row.get("cod_ine_mun") or row.get("COD_INE") or row.get("COD_INE_MUN") or "").strip()
        if not cod:
            # fallback: nombre municipio
            cod = (row.get("nom_mun") or row.get("municipio") or row.get("NOM_MUN") or "").strip()

        natural_id = str(cod).strip().lower()

        doc = base_doc(
            dataset=DATASET,
            source_url=url,
            extra={
                "payload": row,
                "natural_id": natural_id,
                "fetched_at": datetime.now(timezone.utc),
                "delimiter": delim,
            },
        )

        col.update_one(
            {"dataset": DATASET, "natural_id": natural_id},
            {"$set": doc},
            upsert=True,
        )
        upserts += 1

    print(f"OK WFS CSV: rows={len(rows)} upserts={upserts} -> {COLLECTION}")

if __name__ == "__main__":
    main()