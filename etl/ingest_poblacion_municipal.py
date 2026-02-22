# -*- coding: utf-8 -*-

import os
import re
import io
import unicodedata
import pandas as pd
import requests

from .common import get_mongo, base_doc


DATASET = os.getenv("POBLACION_DATASET", "poblacion_municipal_ine")
COLLECTION = os.getenv("POBLACION_COLLECTION", "raw_poblacion_municipal")
URLS = [u.strip() for u in os.getenv("POBLACION_CSV_URLS", "").split(",") if u.strip()]

HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "180"))
HEADERS = {"User-Agent": "etl-runner/1.0"}


def _clean_digits(x):
    if x is None:
        return ""
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return re.sub(r"\D+", "", s)


def norm_cod_ine(x):
    s = _clean_digits(x)
    return s.zfill(5)[-5:] if s else None


def _norm(s):
    if s is None:
        return ""
    if not isinstance(s, str):
        s = str(s)
    s = s.strip().lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _download_csv_df(url):
    r = requests.get(url, timeout=HTTP_TIMEOUT, headers=HEADERS)
    r.raise_for_status()
    raw = r.content.decode("utf-8-sig", errors="replace")
    s = io.StringIO(raw)
    head = s.readline()
    sep = ";" if head.count(";") >= head.count(",") else ","
    s.seek(0)
    df = pd.read_csv(s, sep=sep, dtype=str, engine="python")
    df.columns = [c.strip() for c in df.columns]
    return df


def _pick_col(df, candidates):
    cols = {_norm(c): c for c in df.columns}
    for c in candidates:
        if c in cols:
            return cols[c]
    return None


def main():
    if not URLS:
        print("POBLACION: POBLACION_CSV_URLS vacío -> skip")
        return

    db = get_mongo()
    col = db[COLLECTION]
    col.create_index([("dataset", 1), ("natural_id", 1)], unique=True)

    upserts = 0
    total_rows = 0

    for url in URLS:
        df = _download_csv_df(url)
        total_rows += len(df)

        # INE suele traer algo tipo:
        # - "Código" / "Cod." / "Municipios" / etc.
        # - "Periodo" o "Año"
        # - "Total" / "Ambos sexos" / "Total habitantes" / "Valor"
        ine_col = _pick_col(df, [
            "codigo", "código", "cod", "cod.", "codigo municipio", "codigo_municipio",
            "cod_ine", "cod_ine_mun", "cod ine", "codi", "codi municipi"
        ])

        anyo_col = _pick_col(df, ["periodo", "período", "anyo", "año", "year"])

        val_col = _pick_col(df, ["total", "valor", "value", "ambos sexos", "ambdos sexos", "habitantes", "poblacion", "població"])

        # Si no detecta bien, igualmente guardamos payload, pero intentamos lo mejor posible
        if ine_col is None:
            ine_col = df.columns[0] if len(df.columns) > 0 else None
        if anyo_col is None:
            anyo_col = "Periodo" if "Periodo" in df.columns else ("periodo" if "periodo" in df.columns else None)
        if val_col is None:
            # último recurso: busca una columna que parezca numérica (pero en string)
            for c in df.columns[::-1]:
                if _norm(c) in ("total", "valor", "value"):
                    val_col = c
                    break
            if val_col is None and len(df.columns) >= 3:
                val_col = df.columns[-1]

        for _, r in df.iterrows():
            ine = norm_cod_ine(r.get(ine_col)) if ine_col else None
            if not ine:
                continue

            anyo_raw = r.get(anyo_col) if anyo_col else ""
            anyo_digits = _clean_digits(anyo_raw)
            if len(anyo_digits) >= 4:
                anyo = int(anyo_digits[:4])
            else:
                continue

            pop_raw = r.get(val_col) if val_col else ""
            pop_digits = _clean_digits(pop_raw)
            pop = int(pop_digits) if pop_digits.isdigit() else 0

            natural_id = f"{ine}|{anyo}"

            doc = base_doc(
                dataset=DATASET,
                source_url=url,
                extra={
                    "natural_id": natural_id,
                    "cod_ine": ine,
                    "anyo": anyo,
                    "poblacion": pop,
                    "payload": {k: (r.get(k) if k in df.columns else None) for k in df.columns},
                },
            )

            col.update_one(
                {"dataset": DATASET, "natural_id": natural_id},
                {"$set": doc},
                upsert=True,
            )
            upserts += 1

        print(f"POBLACION OK: {url} rows={len(df)}")

    print(f"OK POBLACION: total_rows={total_rows} upserts={upserts} -> {COLLECTION}")


if __name__ == "__main__":
    main()