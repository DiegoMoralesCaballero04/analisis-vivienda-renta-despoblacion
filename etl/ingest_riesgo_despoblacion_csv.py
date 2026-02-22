# -*- coding: utf-8 -*-

import os
import io
import sys
import csv
import pandas as pd
import requests

from .common import get_mongo, base_doc
from .utils_text import fix_mojibake_df, fix_mojibake_value, norm_cod_ine, norm_name

URL = os.getenv("RIESGO_DESPOB_CSV_URL", "").strip()
OUT_COLLECTION = os.getenv("RIESGO_DESPOB_COLLECTION", "raw_riesgo_despoblacion")
DATASET = os.getenv("RIESGO_DESPOB_DATASET", "riesgo_despoblacion_csv")
HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "240"))

if not URL:
    raise RuntimeError("Falta RIESGO_DESPOB_CSV_URL")


try:
    csv.field_size_limit(sys.maxsize)
except OverflowError:
    csv.field_size_limit(2**31 - 1)


def _find_col(df, candidates):
    cols = {str(c).strip().lower(): c for c in df.columns}
    for cand in candidates:
        if cand in cols:
            return cols[cand]
    return None


def _read_csv_autodetect(txt):
    """
    Intenta leer con sep=None (autodetect) usando engine="python".
    Si falla por rarezas del CSV, intenta detectar separador simple y reintenta.
    """
    try:
        return pd.read_csv(io.StringIO(txt), dtype=str, sep=None, engine="python")
    except Exception:
        # fallback simple: detecta ; o ,
        sample = txt[:20000]
        sep = ";" if sample.count(";") > sample.count(",") else ","
        return pd.read_csv(io.StringIO(txt), dtype=str, sep=sep, engine="python")


def main():
    db = get_mongo()
    col = db[OUT_COLLECTION]

    r = requests.get(URL, timeout=HTTP_TIMEOUT, headers={"User-Agent": "etl-runner/1.0"})
    r.raise_for_status()

    txt = r.content.decode("utf-8-sig", errors="replace")

    df = _read_csv_autodetect(txt)
    df.columns = [str(c).strip() for c in df.columns]
    df = fix_mojibake_df(df)

    # Busca INE / municipio
    ine_col = _find_col(df, [
        "cod_ine", "codigo_ine", "codi_ine", "ine", "codine",
        "cod_ine_mun", "cod_ine_municipio", "cod_ine_mun_d",
        "cod_muni", "cod_municipio", "codi_municipi", "codigo_municipio",
    ])
    muni_col = _find_col(df, [
        "municipio", "municipi", "nom_mun", "nom_municipi", "nombre", "nombre_municipio"
    ])

    # Busca columna de riesgo
    riesgo_col = _find_col(df, [
        "riesgo", "risc", "nivel_riesgo", "nivell_risc", "categoria", "categoría",
        "classificacio", "clasificacion", "índice", "indice", "index",
        "risc_despoblacio", "riesgo_despoblacion", "despoblacion", "despoblamiento",
    ])

    if riesgo_col is None:
        # fallback: intenta una columna que contenga "risc" o "riesg"
        for c in df.columns:
            cl = str(c).lower()
            if "risc" in cl or "riesg" in cl:
                riesgo_col = c
                break

    if riesgo_col is None:
        raise RuntimeError(
            "No detecto columna de riesgo en el CSV. Columnas: %s"
            % list(df.columns)[:60]
        )

    upserts = 0
    for _, row in df.iterrows():
        cod_ine = norm_cod_ine(row.get(ine_col)) if ine_col else None
        municipio = fix_mojibake_value(row.get(muni_col, "")) if muni_col else ""
        riesgo = fix_mojibake_value(row.get(riesgo_col, "")) if riesgo_col else ""

        municipio = (municipio or "").strip()
        riesgo = (riesgo or "").strip()

        natural_id = (cod_ine or norm_name(municipio) or "").strip().lower()
        if not natural_id:
            continue

        doc = base_doc(
            dataset=DATASET,
            source_url=URL,
            extra={
                "natural_id": natural_id,
                "cod_ine": cod_ine,      
                "municipio": municipio,
                "riesgo": riesgo,       
                "riesgo_col": str(riesgo_col),
            },
        )

        col.update_one(
            {"dataset": DATASET, "natural_id": natural_id},
            {"$set": doc},
            upsert=True,
        )
        upserts += 1

    print(f"OK Riesgo despoblación: {upserts} upserts -> {OUT_COLLECTION}")
    print("Riesgo col usada:", riesgo_col)


if __name__ == "__main__":
    main()