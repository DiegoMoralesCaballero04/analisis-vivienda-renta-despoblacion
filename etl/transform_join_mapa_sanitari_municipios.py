import os, re, unicodedata
from datetime import datetime, timezone
from .common import get_mongo

IN_GEO = os.getenv("GEO_COLLECTION", "geo_municipios_cv")
IN_MAPA = os.getenv("MAPA_COLLECTION", "raw_mapa_sanitari_relacion_depzonamuni")
OUT = os.getenv("OUT_COLLECTION", "municipios_mapa_sanitari")
DATASET = os.getenv("OUT_DATASET", "municipios_mapa_sanitari")

def norm_name(s: str) -> str:
    if s is None:
        return ""
    s = s.strip().lower()

    # quita prefijos tipo "400-ALCALA DE XIVERT" -> "alcala de xivert"
    s = re.sub(r"^\s*\d+\s*-\s*", "", s)

    # quita tildes
    s = "".join(
        c for c in unicodedata.normalize("NFKD", s)
        if not unicodedata.combining(c)
    )

    # normaliza separadores
    s = s.replace("·", " ").replace("-", " ").replace("_", " ")
    s = re.sub(r"\s+", " ", s).strip()

    repl = {
        "l eliana": "eliana",
        "l' eliana": "eliana",
        "l'eliana": "eliana",
        "la vall d uixo": "la vall duixo",
        "la vall d'uixo": "la vall duixo",
        "xativa": "xativa", 
    }
    return repl.get(s, s)

def main():
    db = get_mongo()
    geo = db[IN_GEO]
    mapa = db[IN_MAPA]
    out = db[OUT]

    out.create_index([("dataset", 1), ("cod_ine_mun", 1)], unique=True)

    mapa_by_mun = {}
    for d in mapa.find({}, {"payload": 1, "natural_id": 1}):
        p = d.get("payload") or {}
        mun_raw = p.get("Municipio") or ""
        mun_n = norm_name(mun_raw)
        if not mun_n:
            continue
        mapa_by_mun.setdefault(mun_n, []).append(p)

    total = 0
    matched = 0
    missing = 0

    # 2) recorrer municipios oficiales (geo) y engancharle lo que haya
    for g in geo.find({}, {"payload": 1, "geometry": 1, "natural_id": 1}):
        p = g.get("payload") or {}

        cod_ine = p.get("cod_ine_mun") or p.get("cod_ine_mun_d") or p.get("cod_catastro") or None
        nom_val = p.get("nom_mun_val") or ""
        nom_cas = p.get("nom_mun_cas") or ""
        nom_any = nom_val or nom_cas or p.get("nom_mun") or ""

        mun_n = norm_name(nom_any)

        entries = mapa_by_mun.get(mun_n, [])
        if entries:
            matched += 1
        else:
            missing += 1

        doc = {
            "dataset": DATASET,
            "ingested_at": datetime.now(timezone.utc),
            "cod_ine_mun": cod_ine,
            "nombre_municipio": nom_any,
            "nombre_norm": mun_n,
            "provincia": p.get("provincia"),
            "comarca": p.get("comarca"),
            "geometry": g.get("geometry"),
            "mapa_sanitari": entries,  
            "mapa_sanitari_count": len(entries),
        }

        out.update_one(
            {"dataset": DATASET, "cod_ine_mun": cod_ine},
            {"$set": doc},
            upsert=True,
        )
        total += 1

    print(f"OK JOIN: total_municipios={total} matched={matched} missing={missing} -> {OUT}")

if __name__ == "__main__":
    main()