# -*- coding: utf-8 -*-

import os
import re
import unicodedata
import tempfile
import requests
import time
import hashlib
import shutil

import pandas as pd
from pymongo import UpdateOne

from .common import get_mongo, base_doc


COL = os.getenv("EDAD_COLLECTION", "raw_poblacion_edades")
DATASET = os.getenv("EDAD_DATASET", "poblacion_edades_ine")

EDAD_URLS = os.getenv("EDAD_URLS", "").strip()
HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "240"))

CHUNKSIZE = int(os.getenv("EDAD_CHUNKSIZE", "20000"))
BULK_BATCH = int(os.getenv("EDAD_BULK_BATCH", "1000"))
DOWNLOAD_CHUNK_BYTES = int(os.getenv("EDAD_DOWNLOAD_CHUNK_BYTES", str(1024 * 1024)))  # 1MB
DOWNLOAD_LOG_EVERY_MB = int(os.getenv("EDAD_DOWNLOAD_LOG_EVERY_MB", "50"))

# Filtros para acelerar procesamiento
ONLY_CV = os.getenv("EDAD_ONLY_CV", "1").strip() not in ("0", "false", "False", "")
ONLY_DIM_INE = os.getenv("EDAD_ONLY_DIM_INE", "1").strip() not in ("0", "false", "False", "")
DIM_COLLECTION = os.getenv("EDAD_DIM_COLLECTION", "geo_municipios_cv")

# Cache descarga 
CACHE_DIR = os.getenv("EDAD_CACHE_DIR", "/app/cache").strip() or "/app/cache"
KEEP_FILE = os.getenv("EDAD_KEEP_FILE", "1").strip() not in ("0", "false", "False", "")
FORCE_DOWNLOAD = os.getenv("EDAD_FORCE_DOWNLOAD", "0").strip() not in ("0", "false", "False", "")
DOWNLOAD_RETRIES = int(os.getenv("EDAD_DOWNLOAD_RETRIES", "2"))


def _norm(s):
    if s is None:
        return ""
    if not isinstance(s, str):
        s = str(s)
    s = s.strip().lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("/", " ").replace("\\", " ").replace("-", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _clean_digits(x):
    if x is None:
        return ""
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return re.sub(r"\D+", "", s)


def _ine5_from_municipio_text(txt):
    if not txt:
        return None
    s = str(txt).strip()
    m = re.match(r"^\s*(\d{5})\b", s)
    if m:
        return m.group(1)
    m = re.search(r"(\d{5})", s)
    return m.group(1) if m else None


def _is_total_sexo(v):
    if v is None:
        return False
    s = _norm(v)
    return ("total" in s) or ("ambos" in s) or ("ambdues" in s)


def _find_col(columns, candidates_norm):
    """
    1) match exacto normalizado
    2) match substring (para 'Edad (año a año)')
    """
    cols_norm_map = {_norm(c): c for c in columns}

    for cand in candidates_norm:
        if cand in cols_norm_map:
            return cols_norm_map[cand]

    for c in columns:
        cn = _norm(c)
        for cand in candidates_norm:
            if cand and cand in cn:
                return c

    return None


def _detect_sep_from_file(path):
    with open(path, "rb") as f:
        head = f.readline().decode("utf-8", errors="replace")
    return ";" if head.count(";") >= head.count(",") else ","


def _url_cache_path(url):
    os.makedirs(CACHE_DIR, exist_ok=True)
    h = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    fname = "edad_ine_%s.csv" % h
    return os.path.join(CACHE_DIR, fname)


def _download_stream(url, out_path):
    r = requests.get(url, timeout=HTTP_TIMEOUT, headers={"User-Agent": "etl-runner/1.0"}, stream=True)
    r.raise_for_status()

    total = r.headers.get("Content-Length")
    total = int(total) if total and total.isdigit() else None

    downloaded = 0
    last_log_mb = 0
    t0 = time.time()

    with open(out_path, "wb") as f:
        for chunk in r.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
            if not chunk:
                continue
            f.write(chunk)
            downloaded += len(chunk)

            mb = downloaded // (1024 * 1024)
            if mb - last_log_mb >= DOWNLOAD_LOG_EVERY_MB:
                last_log_mb = mb
                if total:
                    pct = (downloaded * 100.0) / total
                    print("EDADES download: %.1f%% (%d MB / %d MB) -> %s" % (pct, mb, total // (1024 * 1024), out_path))
                else:
                    print("EDADES download: %d MB -> %s" % (mb, out_path))

    dt = time.time() - t0
    print("EDADES download DONE: %d MB in %.1fs -> %s" % (downloaded // (1024 * 1024), dt, out_path))


def _download_to_local(url):
    """
    Descarga con cache: si ya existe, se reutiliza.
    Devuelve path local.
    """
    cache_path = _url_cache_path(url)

    if (not FORCE_DOWNLOAD) and os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
        sz = os.path.getsize(cache_path) // (1024 * 1024)
        print("EDADES cache HIT: %s (%d MB)" % (cache_path, sz))
        return cache_path

    # descarga a tmp y luego move (para no dejar fichero corrupto)
    tmp_fd, tmp_path = tempfile.mkstemp(prefix="edad_dl_", suffix=".csv")
    os.close(tmp_fd)

    try:
        last_err = None
        for attempt in range(1, DOWNLOAD_RETRIES + 2): 
            try:
                print("EDADES cache MISS: downloading (attempt %d) -> %s" % (attempt, tmp_path))
                _download_stream(url, tmp_path)
                # move atómico
                shutil.move(tmp_path, cache_path)
                print("EDADES cache SAVED:", cache_path)
                return cache_path
            except Exception as e:
                last_err = e
                print("EDADES download ERROR:", type(e).__name__, str(e))
                # backoff suave
                time.sleep(2 * attempt)

        raise last_err
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def _load_valid_ine(db):
    if not ONLY_DIM_INE:
        return None
    try:
        dim = db[DIM_COLLECTION]
        vals = dim.find({"cod_ine": {"$exists": True}}, {"cod_ine": 1})
        valid = set()
        for d in vals:
            v = d.get("cod_ine")
            if v:
                valid.add(str(v).zfill(5))
        if valid:
            print("EDADES valid_ine loaded from %s: %d" % (DIM_COLLECTION, len(valid)))
            return valid
        print("EDADES valid_ine empty in %s -> no exact filtering" % DIM_COLLECTION)
        return None
    except Exception as e:
        print("EDADES valid_ine load failed -> no exact filtering:", type(e).__name__, str(e))
        return None


def _is_cv_ine(ine5):
    return ine5.startswith("03") or ine5.startswith("12") or ine5.startswith("46")


def main():
    if not EDAD_URLS:
        print("EDADES: sin URL aún -> skip limpio")
        return

    db = get_mongo()
    col = db[COL]
    valid_ine = _load_valid_ine(db)

    urls = [u.strip() for u in EDAD_URLS.split(",") if u.strip()]

    total_rows_seen = 0
    total_rows_used = 0
    total_ops = 0

    for url in urls:
        print("EDADES start:", url)

        path = _download_to_local(url)
        sep = _detect_sep_from_file(path)

        cols0 = list(pd.read_csv(path, sep=sep, dtype=str, nrows=0, engine="python").columns)
        cols0 = [str(c).strip() for c in cols0]

        c_muni = _find_col(cols0, ["municipios", "municipio"])
        c_sexo = _find_col(cols0, ["sexo"])
        c_edad = _find_col(cols0, ["edad", "edat"])
        c_periodo = _find_col(cols0, ["periodo", "periode", "anyo", "anio", "any", "year"])
        c_total = _find_col(cols0, ["total", "poblacion", "població", "valor"])

        print("EDADES cols picked:", {"muni": c_muni, "sexo": c_sexo, "edad": c_edad, "periodo": c_periodo, "total": c_total})

        if not c_muni or not c_sexo or not c_periodo or not c_total or not c_edad:
            raise RuntimeError("EDADES: no detecto columnas mínimas. Tengo: %s" % (cols0[:50],))

        usecols = [c_muni, c_sexo, c_edad, c_periodo, c_total]

        ops = []
        rows_seen_url = 0
        rows_used_url = 0
        chunk_idx = 0

        reader = pd.read_csv(
            path,
            sep=sep,
            dtype=str,
            engine="python",
            usecols=usecols,
            chunksize=CHUNKSIZE,
        )

        for chunk in reader:
            chunk_idx += 1
            rows_seen_url += len(chunk)
            total_rows_seen += len(chunk)

            if chunk_idx % 10 == 0:
                print("EDADES progress: chunks=%d rows_seen=%d rows_used=%d ops=%d" % (chunk_idx, rows_seen_url, rows_used_url, total_ops))

            # filtra sexo total
            chunk = chunk[chunk[c_sexo].apply(_is_total_sexo)]
            if chunk.empty:
                continue

            for _, r in chunk.iterrows():
                ine = _ine5_from_municipio_text(r.get(c_muni))
                if not ine:
                    continue

                # filtro CV 
                if ONLY_CV and (not _is_cv_ine(ine)):
                    continue

                # filtro exacto a tus 542 (si está disponible)
                if valid_ine is not None and ine not in valid_ine:
                    continue

                ydigits = _clean_digits(r.get(c_periodo))
                if not ydigits:
                    continue
                try:
                    y = int(ydigits)
                except Exception:
                    continue

                edad_raw = (r.get(c_edad) or "").strip()
                if not edad_raw:
                    continue

                pdigits = _clean_digits(r.get(c_total)) or "0"
                try:
                    p = int(pdigits)
                except Exception:
                    p = 0

                doc = base_doc(
                    dataset=DATASET,
                    source_url=url,
                    extra={"cod_ine": ine, "anyo": y, "edad": edad_raw, "poblacion": p},
                )

                ops.append(
                    UpdateOne(
                        {"dataset": DATASET, "cod_ine": ine, "anyo": y, "edad": edad_raw},
                        {"$set": doc},
                        upsert=True,
                    )
                )

                rows_used_url += 1
                total_rows_used += 1

                if len(ops) >= BULK_BATCH:
                    col.bulk_write(ops, ordered=False)
                    total_ops += len(ops)
                    ops = []

        if ops:
            col.bulk_write(ops, ordered=False)
            total_ops += len(ops)

        print("EDADES OK:", url, "sep=", sep, "rows_seen=", rows_seen_url, "rows_used=", rows_used_url, "ops=", total_ops, "file=", path)

        if not KEEP_FILE:
            try:
                os.remove(path)
                print("EDADES cache removed:", path)
            except Exception as e:
                print("EDADES cache remove failed:", type(e).__name__, str(e))

    print("OK EDADES: rows_seen=%s rows_used=%s ops=%s -> %s" % (total_rows_seen, total_rows_used, total_ops, COL))


if __name__ == "__main__":
    main()