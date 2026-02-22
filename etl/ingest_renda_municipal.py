# -*- coding: utf-8 -*-

import os
import re
import csv
import unicodedata
import requests

from pymongo import UpdateOne

from .common import get_mongo, base_doc


COL = os.getenv("RENDA_COLLECTION", "raw_renda_municipal")
DATASET = os.getenv("RENDA_DATASET", "renda_municipal_ine")

# Si RENDA_URLS viene vacío, usamos por defecto las 3 provincias CV
DEFAULT_RENDA_URLS_CV = [
    "https://www.ine.es/jaxiT3/files/t/csv_bdsc/30833.csv",  # Alicante/Alacant
    "https://www.ine.es/jaxiT3/files/t/csv_bdsc/30962.csv",  # Castellón/Castelló
    "https://www.ine.es/jaxiT3/files/t/csv_bdsc/31250.csv",  # Valencia/València
]

RENDA_URLS = os.getenv("RENDA_URLS", "").strip()

# Si lo dejas vacío, NO filtra por indicador
RENDA_INDICATOR_CONTAINS = os.getenv("RENDA_INDICATOR_CONTAINS", "renta neta media por persona").strip()

HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "180"))
BULK_BATCH = int(os.getenv("RENDA_BULK_BATCH", "1000"))

RENDA_DEBUG = os.getenv("RENDA_DEBUG", "0").strip() in ("1", "true", "True", "yes", "YES")


def _norm(s):
    if s is None:
        return ""
    if not isinstance(s, str):
        s = str(s)

    s = s.replace(u"\ufeff", "").replace(u"ï»¿", "")
    s = s.strip().lower()
    s = unicodedata.normalize("NFKD", s)
    s = u"".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("/", " ").replace("\\", " ").replace("-", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _ine5_from_municipio_text(txt):
    """
    Soporta formatos típicos del INE:
      - "03027 Beniardà"              -> 03027
      - "3027 Beniardà"               -> 03027
      - "46 007 València"             -> 46007
      - "46.007 València"             -> 46007
      - "12 081 Navajas"              -> 12081
    """
    if not txt:
        return None

    s = str(txt).strip().replace(u"\ufeff", "").replace(u"ï»¿", "")

    m = re.match(r"^\s*(\d{5})\b", s)
    if m:
        return m.group(1)

    m = re.match(r"^\s*(\d{1,2})\D+(\d{3})\b", s)
    if m:
        return m.group(1).zfill(2) + m.group(2).zfill(3)

    m = re.match(r"^\s*(\d{4})\b", s)
    if m:
        return m.group(1).zfill(5)

    m = re.search(r"\b(\d{5})\b", s)
    if m:
        return m.group(1)

    m = re.search(r"\b(\d{1,2})\D+(\d{3})\b", s)
    if m:
        return m.group(1).zfill(2) + m.group(2).zfill(3)

    return None


def _parse_number_es(x):
    if x is None:
        return None
    s = str(x).strip()
    if not s:
        return None

    s = s.replace(" ", "").replace(u"\xa0", "")
    s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except Exception:
        return None


def _detect_delimiter(header_line):
    return ";" if header_line.count(";") >= header_line.count(",") else ","


def _find_key(keys, candidates_norm):
    mapping = {_norm(k): k for k in keys}
    for cand in candidates_norm:
        if cand in mapping:
            return mapping[cand]
    return None


def _load_valid_ine_cv(db):
    valid = set()
    cur = db["geo_municipios_cv"].find({}, {"properties": 1, "cod_ine": 1, "cod_ine_mun": 1})
    for d in cur:
        props = d.get("properties") or {}
        ine = (
            props.get("cod_ine_mun")
            or props.get("cod_ine")
            or d.get("cod_ine_mun")
            or d.get("cod_ine")
        )
        if ine:
            valid.add(str(ine).zfill(5))
    return valid


def main():
    db = get_mongo()
    col = db[COL]

    valid_ine = _load_valid_ine_cv(db)
    print("RENDA valid_ine loaded from geo_municipios_cv:", len(valid_ine))
    if RENDA_DEBUG:
        print("RENDA valid_ine sample:", list(sorted(valid_ine))[:10])

    # URLs: si no te pasan nada, usamos CV; si te pasan algo, usamos eso.
    if RENDA_URLS:
        urls = [u.strip() for u in RENDA_URLS.split(",") if u.strip()]
    else:
        urls = list(DEFAULT_RENDA_URLS_CV)

    ind_contains = _norm(RENDA_INDICATOR_CONTAINS)

    total_rows_seen = 0
    total_rows_used = 0
    total_upserts = 0

    for url in urls:
        rows_seen_url = 0
        rows_used_url = 0

        c_no_ine = 0
        c_not_cv = 0
        c_ind_no_match = 0
        c_bad_year = 0
        c_bad_val = 0

        r = requests.get(url, timeout=HTTP_TIMEOUT, headers={"User-Agent": "etl-runner/1.0"}, stream=True)
        r.raise_for_status()

        it = r.iter_lines(decode_unicode=True)

        try:
            header_line = next(it)
        except StopIteration:
            print("RENDA WARNING: vacío ->", url)
            continue

        header_line = header_line.replace(u"\ufeff", "").replace(u"ï»¿", "")
        delim = _detect_delimiter(header_line)

        def gen_lines():
            yield header_line
            for line in it:
                yield line

        reader = csv.DictReader(gen_lines(), delimiter=delim)

        first = None
        for row in reader:
            first = row
            break

        if not first:
            print("RENDA WARNING: sin filas ->", url)
            continue

        keys = list(first.keys())

        k_muni = _find_key(keys, ["municipios", "municipio"])
        k_ind = _find_key(keys, [
            "indicadores de renta media y mediana",
            "indicadores de renta",
            "indicadores",
            "indicador",
            "indicadors",
        ])
        k_periodo = _find_key(keys, ["periodo", "periode", "anyo", "anio", "any", "year"])
        k_total = _find_key(keys, ["total", "valor", "dato", "importe", "euros"])

        print("RENDA cols picked:", {"muni": k_muni, "ind": k_ind, "periodo": k_periodo, "total": k_total})

        if not k_muni or not k_ind or not k_periodo or not k_total:
            raise RuntimeError("RENDA: no detecto columnas clave. Keys: %s" % (keys[:80],))

        ops = []

        def flush_ops():
            nonlocal total_upserts
            if not ops:
                return
            res = col.bulk_write(ops, ordered=False)
            total_upserts += (res.upserted_count + res.modified_count)
            ops[:] = []

        def push_doc(ine, y, ind_txt, val):
            nonlocal rows_used_url, total_rows_used

            doc = base_doc(
                dataset=DATASET,
                source_url=url,
                extra={
                    "cod_ine": ine,
                    "anyo": y,
                    "indicador": ind_txt,
                    "renda": float(val),
                },
            )

            ops.append(
                UpdateOne(
                    {"dataset": DATASET, "cod_ine": ine, "anyo": y, "indicador": ind_txt},
                    {"$set": doc},
                    upsert=True,
                )
            )

            rows_used_url += 1
            total_rows_used += 1

            if len(ops) >= BULK_BATCH:
                flush_ops()

        def process_row(row):
            nonlocal rows_seen_url, total_rows_seen
            nonlocal c_no_ine, c_not_cv, c_ind_no_match, c_bad_year, c_bad_val

            rows_seen_url += 1
            total_rows_seen += 1

            muni_txt = row.get(k_muni)
            ine = _ine5_from_municipio_text(muni_txt)
            if not ine:
                c_no_ine += 1
                return

            if ine not in valid_ine:
                c_not_cv += 1
                return

            ind = row.get(k_ind)
            if ind_contains and (ind_contains not in _norm(ind)):
                c_ind_no_match += 1
                return

            per = row.get(k_periodo)
            m = re.search(r"\b(\d{4})\b", str(per))
            if not m:
                c_bad_year += 1
                return
            y = int(m.group(1))

            val = _parse_number_es(row.get(k_total))
            if val is None:
                c_bad_val += 1
                return

            push_doc(ine, y, str(ind).strip(), val)

        process_row(first)
        for row in reader:
            process_row(row)

        flush_ops()

        print(
            "RENDA OK:", url,
            "delimiter=", repr(delim),
            "rows_seen=", rows_seen_url,
            "rows_used=", rows_used_url,
            "| discards:",
            "no_ine=", c_no_ine,
            "not_cv=", c_not_cv,
            "ind_nomatch=", c_ind_no_match,
            "bad_year=", c_bad_year,
            "bad_val=", c_bad_val
        )

    print("OK RENDA: total_rows_seen=%s rows_used=%s upserts~=%s -> %s" % (total_rows_seen, total_rows_used, total_upserts, COL))


if __name__ == "__main__":
    main()