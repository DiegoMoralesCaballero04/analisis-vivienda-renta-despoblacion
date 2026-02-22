# -*- coding: utf-8 -*-

import os
import re
import io
import unicodedata
from collections import defaultdict

import pandas as pd
import requests
from pymongo import MongoClient


EVHA_OFERTADAS_URL_DEFAULT = (
    "https://dadesobertes.gva.es/dataset/588b9fca-d5ae-4c20-898f-c6be5b4d5e80/"
    "resource/17f51cb0-8d4a-465f-a751-6c80eca11a6f/download/viv_evha_ofertadas.csv"
)
EVHA_ADJUDICADAS_URL_DEFAULT = (
    "https://dadesobertes.gva.es/dataset/588b9fca-d5ae-4c20-898f-c6be5b4d5e80/"
    "resource/78d518d1-1e40-4d41-90fd-f0db4f145ff8/download/viv_evha_adjudicadas.csv"
)
VUT_URL_DEFAULT = (
    "https://dadesobertes.gva.es/dataset/758f8f8e-c5af-4622-b268-a6c591710a51/"
    "resource/b1bdc28e-9813-422a-ab7a-63c21290493d/download/lista-de-viviendas-turisticas.csv"
)

HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "180"))
OUT_DIR = os.getenv("OUT_DIR", "/app/output")

COL_POBLACION = os.getenv("POBLACION_COLLECTION", "raw_poblacion_municipal")
DATASET_POBLACION = os.getenv("POBLACION_DATASET", "poblacion_municipal_ine")

COL_RENDA = os.getenv("RENDA_COLLECTION", "raw_renda_municipal")
DATASET_RENDA = os.getenv("RENDA_DATASET", "renda_municipal_ine")

COL_EDADES = os.getenv("EDAD_COLLECTION", "raw_poblacion_edades")
DATASET_EDADES = os.getenv("EDAD_DATASET", "poblacion_edades_ine")

COL_RIESGO = os.getenv("RIESGO_DESPOB_COLLECTION", "raw_riesgo_despoblacion")
DATASET_RIESGO = os.getenv("RIESGO_DESPOB_DATASET", "riesgo_despoblacion_csv")

def _load_renda_latest_map(db):
    col = db[COL_RENDA]
    cur = col.find(
        {"dataset": DATASET_RENDA},
        {"_id": 0, "cod_ine": 1, "anyo": 1, "renda": 1}
    )

    best_year = {}
    best_val = {}

    for d in cur:
        ine = _ine5_from_parts(d.get("cod_ine"))
        if not ine:
            continue
        try:
            y = int(d.get("anyo"))
        except Exception:
            continue
        try:
            v = float(d.get("renda"))
        except Exception:
            continue

        if (ine not in best_year) or (y > best_year[ine]):
            best_year[ine] = y
            best_val[ine] = v

    return best_val

def _age_to_int(age_raw):
    if age_raw is None:
        return None
    s = str(age_raw).strip()
    if not s:
        return None
    if _norm(s) == "total":
        return None
    m = re.search(r"(\d+)", s)
    if not m:
        return None
    try:
        return int(m.group(1))
    except Exception:
        return None


def _load_envejecimiento_index_map(db):
    """
    Devuelve {ine: float} con índice de envejecimiento del último año disponible:
    index = (pop_65_plus / pop_0_14) * 100
    """
    col = db[COL_EDADES]
    cur = col.find(
        {"dataset": DATASET_EDADES},
        {"_id": 0, "cod_ine": 1, "anyo": 1, "edad": 1, "poblacion": 1}
    )

    # acumulamos por (ine,year): pop_0_14, pop_65_plus
    acc = {}
    for d in cur:
        ine = _ine5_from_parts(d.get("cod_ine"))
        if not ine:
            continue
        try:
            y = int(d.get("anyo"))
        except Exception:
            continue

        age = _age_to_int(d.get("edad"))
        if age is None:
            continue

        try:
            p = int(d.get("poblacion") or 0)
        except Exception:
            p = 0

        key = (ine, y)
        if key not in acc:
            acc[key] = {"p0_14": 0, "p65p": 0}

        if 0 <= age <= 14:
            acc[key]["p0_14"] += p
        if age >= 65:
            acc[key]["p65p"] += p

    # elegimos último año por ine
    last_year = {}
    out = {}
    for (ine, y), v in acc.items():
        if (ine not in last_year) or (y > last_year[ine]):
            last_year[ine] = y

    for ine, y in last_year.items():
        v = acc.get((ine, y), {"p0_14": 0, "p65p": 0})
        base = float(v["p0_14"])
        if base <= 0:
            out[ine] = 0.0
        else:
            out[ine] = (float(v["p65p"]) / base) * 100.0

    return out

def _norm(s: str) -> str:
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


def _clean_digits(x) -> str:
    if x is None:
        return ""
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return re.sub(r"\D+", "", s)


def _ine5_from_parts(cod_municipio, cod_provincia=None):
    m = _clean_digits(cod_municipio)
    p = _clean_digits(cod_provincia) if cod_provincia is not None else ""

    if not m:
        return None

    if len(m) == 5:
        return m.zfill(5)

    if len(m) == 3 and len(p) == 2:
        return (p + m).zfill(5)

    if len(m) == 4:
        return ("0" + m)

    if len(m) > 5:
        return m[-5:]

    return m.zfill(5)


def _download_csv_df(url: str) -> pd.DataFrame:
    r = requests.get(url, timeout=HTTP_TIMEOUT, headers={"User-Agent": "etl-runner/1.0"})
    r.raise_for_status()

    raw = r.content.decode("utf-8-sig", errors="replace")
    s = io.StringIO(raw)

    head = s.readline()
    sep = ";" if head.count(";") >= head.count(",") else ","
    s.seek(0)

    df = pd.read_csv(s, sep=sep, dtype=str, engine="python")
    df.columns = [c.strip() for c in df.columns]
    return df


def _find_col(df: pd.DataFrame, candidates_norm):
    cols = {_norm(c): c for c in df.columns}
    for cand in candidates_norm:
        if cand in cols:
            return cols[cand]
    return None


def _find_first_numeric_like(df: pd.DataFrame, preferred_norm_prefixes=("num_", "n_")):
    for c in df.columns:
        cn = _norm(c).replace(" ", "_")
        if any(cn.startswith(p) for p in preferred_norm_prefixes):
            return c
    for c in df.columns:
        cn = _norm(c)
        if "num" in cn or "cantidad" in cn:
            return c
    return None


def _agg_evha_sum(url: str):
    df = _download_csv_df(url)

    cod_mun = _find_col(df, [
        "cod_municipio", "cod_muni", "codi_municipi", "codigo_municipio",
        "cod_ine", "cod_ine_mun", "municipio_cod", "municipi_cod"
    ])
    cod_prov = _find_col(df, [
        "cod_provincia", "codi_provincia", "codigo_provincia", "cod_prov",
        "provincia_cod", "provincia_codigo"
    ])
    municipio = _find_col(df, [
        "municipio", "municipi", "nom_mun", "nombre_municipio",
        "municipio_nombre", "municipi_nombre", "nom_municipi"
    ])
    provincia = _find_col(df, [
        "provincia", "provincia_nom", "nom_prov", "provincia_nombre",
        "nom_provincia"
    ])

    numcol = _find_first_numeric_like(df)
    if numcol is None:
        raise RuntimeError(f"EVHA: no detecto columna numérica en {url}. Columnas: {list(df.columns)[:40]}")

    out = defaultdict(int)

    if cod_mun:
        for _, r in df.iterrows():
            ine = _ine5_from_parts(r.get(cod_mun), r.get(cod_prov) if cod_prov else None)
            if not ine:
                continue
            n = _clean_digits(r.get(numcol)) or "0"
            out[ine] += int(n) if n.isdigit() else 0
        return dict(out)

    if not municipio:
        raise RuntimeError(f"EVHA: no hay cod_municipio ni municipio en {url}. Columnas: {list(df.columns)[:40]}")

    for _, r in df.iterrows():
        muni = _norm(r.get(municipio))
        prov = _norm(r.get(provincia)) if provincia else ""
        key = (prov + "|" + muni) if prov else muni
        if not muni:
            continue
        n = _clean_digits(r.get(numcol)) or "0"
        out[key] += int(n) if n.isdigit() else 0

    return dict(out)


def _agg_vut_count_rows(url: str):
    df = _download_csv_df(url)

    cod_mun = _find_col(df, [
        "cod_municipio", "cod_muni", "codi_municipi", "codigo_municipio",
        "cod_ine", "cod_ine_mun", "municipio_cod", "municipi_cod"
    ])
    cod_prov = _find_col(df, [
        "cod_provincia", "codi_provincia", "codigo_provincia", "cod_prov",
        "provincia_cod", "provincia_codigo"
    ])
    municipio = _find_col(df, [
        "municipio", "municipi", "nom_mun", "nombre_municipio",
        "municipio_nombre", "municipi_nombre", "nom_municipi"
    ])
    provincia = _find_col(df, [
        "provincia", "nom_prov", "provincia_nombre", "nom_provincia"
    ])

    out = defaultdict(int)

    if cod_mun:
        for _, r in df.iterrows():
            ine = _ine5_from_parts(r.get(cod_mun), r.get(cod_prov) if cod_prov else None)
            if not ine:
                continue
            out[ine] += 1
        return dict(out)

    if not municipio:
        raise RuntimeError(f"VUT: no hay cod_municipio ni municipio en {url}. Columnas: {list(df.columns)[:40]}")

    for _, r in df.iterrows():
        muni = _norm(r.get(municipio))
        prov = _norm(r.get(provincia)) if provincia else ""
        key = (prov + "|" + muni) if prov else muni
        if not muni:
            continue
        out[key] += 1

    return dict(out)


def _load_poblacion_maps(db):
    col = db[COL_POBLACION]

    cur = col.find(
        {"dataset": DATASET_POBLACION},
        {"_id": 0, "cod_ine": 1, "anyo": 1, "poblacion": 1}
    )

    by_ine = defaultdict(list)
    for d in cur:
        ine = _ine5_from_parts(d.get("cod_ine"))
        if not ine:
            continue
        anyo = d.get("anyo")
        try:
            anyo = int(anyo)
        except Exception:
            continue
        try:
            pop = int(d.get("poblacion") or 0)
        except Exception:
            pop = 0
        by_ine[ine].append((anyo, pop))

    pop_latest = {}
    pop_change_5y = {}

    for ine, series in by_ine.items():
        series.sort(key=lambda x: x[0])
        latest_year, latest_pop = series[-1]
        pop_latest[ine] = int(latest_pop)

        target_year = latest_year - 5
        base_pop = None
        for y, p in series:
            if y == target_year:
                base_pop = p
                break

        if base_pop is None or int(base_pop) <= 0:
            pop_change_5y[ine] = 0.0
        else:
            pop_change_5y[ine] = ((latest_pop - base_pop) / float(base_pop)) * 100.0

    return pop_latest, pop_change_5y


def _load_riesgo_map(db):
    col = db[COL_RIESGO]
    out = {}

    cur = col.find(
        {"dataset": DATASET_RIESGO},
        {"_id": 0, "cod_ine": 1, "riesgo": 1, "payload": 1}
    )
    for d in cur:
        payload = d.get("payload") or {}
        ine = _ine5_from_parts(
            d.get("cod_ine")
            or payload.get("cod_ine")
            or payload.get("COD_INE")
            or payload.get("cod_ine_mun")
        )
        if not ine:
            continue

        r = d.get("riesgo")
        if r is None:
            r = payload.get("riesgo") or payload.get("Riesgo")
        if r is None:
            r = ""
        out[ine] = str(r).strip()

    return out


def main():
    mongo_uri = os.environ.get("MONGO_URI")
    mongo_db = os.environ.get("MONGO_DB", "principal")
    if not mongo_uri:
        raise RuntimeError("Falta MONGO_URI")

    os.makedirs(OUT_DIR, exist_ok=True)

    db = MongoClient(mongo_uri)[mongo_db]

    rows = []
    for d in db["geo_municipios_cv"].find({}, {"_id": 0, "cod_muni": 1, "nombre": 1, "properties": 1}):
        ine = _ine5_from_parts(d.get("cod_muni"))
        if not ine:
            continue

        props = d.get("properties") or {}
        municipio = d.get("nombre") or props.get("nom_mun") or props.get("municipio") or ""
        provincia = props.get("provincia") or ""
        comarca = props.get("comarca") or ""

        rows.append({
            "cod_ine": ine,
            "municipio": municipio,
            "provincia": provincia,
            "comarca": comarca,
            "key_muni": _norm(municipio),
            "key_join": _norm(provincia) + "|" + _norm(municipio),
        })

    dim = pd.DataFrame(rows).drop_duplicates(subset=["cod_ine"]).reset_index(drop=True)
    print("DIM rows:", len(dim), "unique INE:", dim["cod_ine"].nunique())

    dept_cnt = {}
    zona_cnt = {}
    for d in db["municipios_enriched"].find({}, {"_id": 0, "cod_ine": 1, "departamentos_salud": 1, "zonas_basicas": 1}):
        ine = _ine5_from_parts(d.get("cod_ine"))
        if not ine:
            continue
        dept_cnt[ine] = int(d.get("departamentos_salud") or 0)
        zona_cnt[ine] = int(d.get("zonas_basicas") or 0)
    print("ENRICH keys:", len(dept_cnt))

    evha_of_url = os.getenv("EVHA_OFERTADAS_URL") or EVHA_OFERTADAS_URL_DEFAULT
    evha_ad_url = os.getenv("EVHA_ADJUDICADAS_URL") or EVHA_ADJUDICADAS_URL_DEFAULT
    vut_url = os.getenv("VUT_URL") or VUT_URL_DEFAULT

    evha_of = _agg_evha_sum(evha_of_url)
    evha_ad = _agg_evha_sum(evha_ad_url)
    vut_cnt = _agg_vut_count_rows(vut_url)

    pop_latest_by_ine, pop_change_5y_by_ine = _load_poblacion_maps(db)
    riesgo_by_ine = _load_riesgo_map(db)

    def map_by_ine_or_name(m: dict, df: pd.DataFrame) -> pd.Series:
        a = df["cod_ine"].map(m)
        b = df["key_join"].map(m)
        c = df["key_muni"].map(m)
        return a.fillna(b).fillna(c).fillna(0)

    out = dim.copy()

    out["evha_ofertadas"] = map_by_ine_or_name(evha_of, out).astype(int)
    out["evha_adjudicadas"] = map_by_ine_or_name(evha_ad, out).astype(int)
    out["viviendas_turisticas"] = map_by_ine_or_name(vut_cnt, out).astype(int)

    out["departamentos_salud"] = out["cod_ine"].map(dept_cnt).fillna(0).astype(int)
    out["zonas_basicas"] = out["cod_ine"].map(zona_cnt).fillna(0).astype(int)

    out["poblacion_latest"] = out["cod_ine"].map(pop_latest_by_ine).fillna(0).astype(int)
    out["pob_change_pct_5y"] = out["cod_ine"].map(pop_change_5y_by_ine).fillna(0.0).astype(float)

    out["riesgo_despoblacion"] = out["cod_ine"].map(riesgo_by_ine).fillna("").astype(str).fillna("").str.strip()
    
    # Renda + envelliment
    renda_latest_by_ine = _load_renda_latest_map(db)
    envelliment_idx_by_ine = _load_envejecimiento_index_map(db)

    out["renda_media_latest"] = out["cod_ine"].map(renda_latest_by_ine).fillna(0.0).astype(float)
    out["index_envelliment"] = out["cod_ine"].map(envelliment_idx_by_ine).fillna(0.0).astype(float)

    SUPER_MODE = os.getenv("SUPERPOBLACION_MODE", "vut_abs_threshold")
    VUT_ABS = int(os.getenv("VUT_ABS_THRESHOLD", "50"))
    VUT_PER_1000 = float(os.getenv("VUT_PER_1000_THRESHOLD", "50"))

    if SUPER_MODE == "vut_per_1000":
        pop = pd.to_numeric(out["poblacion_latest"], errors="coerce").astype("float64")
        vut = pd.to_numeric(out["viviendas_turisticas"], errors="coerce").astype("float64")

        rate = pd.Series(0.0, index=out.index, dtype="float64")
        mask = pop > 0
        rate.loc[mask] = (vut.loc[mask] / pop.loc[mask]) * 1000.0

        out["superpoblacion"] = (rate >= VUT_PER_1000).astype(int)
        out["superpoblacion_mode"] = "vut_per_1000"
    else:
        out["superpoblacion"] = (out["viviendas_turisticas"] >= VUT_ABS).astype(int)
        out["superpoblacion_mode"] = "vut_abs_threshold"

    out_final = out[[
        "cod_ine", "municipio", "provincia", "comarca",
        "evha_ofertadas", "evha_adjudicadas",
        "viviendas_turisticas", "departamentos_salud", "zonas_basicas",
        "riesgo_despoblacion",
        "poblacion_latest", "pob_change_pct_5y",
        "superpoblacion", "superpoblacion_mode",
        "renda_media_latest",
        "index_envelliment",
    ]].copy()

    p_out = os.path.join(OUT_DIR, "powerbi_fact_municipio__OK__utf8sig.csv")
    out_final.to_csv(p_out, index=False, encoding="utf-8-sig")

    riesgo_series = out_final["riesgo_despoblacion"].astype(str).fillna("").str.strip()
    riesgo_nonempty = riesgo_series[riesgo_series != ""]

    riesgo_counts = out_final["riesgo_despoblacion"].value_counts(dropna=False).to_dict()
    sums = {
        "evha_ofertadas": int(out_final["evha_ofertadas"].sum()),
        "evha_adjudicadas": int(out_final["evha_adjudicadas"].sum()),
        "viviendas_turisticas": int(out_final["viviendas_turisticas"].sum()),
        "departamentos_salud": int(out_final["departamentos_salud"].sum()),
        "zonas_basicas": int(out_final["zonas_basicas"].sum()),
        "superpoblacion": int(out_final["superpoblacion"].sum()),
        "poblacion_latest": int(out_final["poblacion_latest"].sum()),
        "riesgo_rows_nonempty": int((out_final["riesgo_despoblacion"].fillna("").astype(str).str.len() > 0).sum()),
        "riesgo_distinct": int(len({k for k in riesgo_counts.keys() if str(k).strip() != ""})),
    }
    print("RIESGO top:", {str(k): int(v) for k, v in list(riesgo_counts.items())[:10]})

    print("OK ->", p_out, "rows=", len(out_final))
    print("SUMS:", sums)
    if len(riesgo_nonempty) > 0:
        print("RIESGO top:", riesgo_nonempty.value_counts().head(10).to_dict())

    chk = pd.read_csv(p_out, dtype=str)
    chk["poblacion_latest"] = pd.to_numeric(chk["poblacion_latest"], errors="coerce").fillna(0).astype(int)
    print("READBACK SUM poblacion_latest:", int(chk["poblacion_latest"].sum()))
    if "riesgo_despoblacion" in chk.columns:
        rr = chk["riesgo_despoblacion"].astype(str).fillna("").str.strip()
        print("READBACK riesgo nonempty:", int((rr != "").sum()))


if __name__ == "__main__":
    main()

import os
import re
import csv
import unicodedata
import requests

from pymongo import UpdateOne

from .common import get_mongo, base_doc


COL = os.getenv("RENDA_COLLECTION", "raw_renda_municipal")
DATASET = os.getenv("RENDA_DATASET", "renda_municipal_ine")

RENDA_URLS = os.getenv("RENDA_URLS", "").strip()
RENDA_INDICATOR_CONTAINS = os.getenv("RENDA_INDICATOR_CONTAINS", "renta neta media por persona").strip()

HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "180"))
BULK_BATCH = int(os.getenv("RENDA_BULK_BATCH", "1000"))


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
    Soporta formatos tipo:
      - "03027 Beniardà"
      - "3027 Beniardà"
      - "46 007 València"
      - "46.007 València"
      - "46007 València"
    Devuelve INE normalizado a 5 dígitos.
    """
    if not txt:
        return None

    s = str(txt).strip().replace(u"\ufeff", "").replace(u"ï»¿", "")

    m = re.match(r"^\s*([0-9][0-9\.\s]{2,10})\b", s)
    if m:
        digits = re.sub(r"\D+", "", m.group(1))  
        if 3 <= len(digits) <= 5:
            return digits.zfill(5)
        if len(digits) > 5:
            return digits[:5].zfill(5)

    m = re.search(r"([0-9]{3,5})", s)
    if not m:
        return None

    code = m.group(1)
    return code.zfill(5)


def _parse_number_es(x):
    if x is None:
        return None
    s = str(x).strip()
    if not s:
        return None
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
    """
    Carga los 542 INE (5 dígitos) de CV desde geo_municipios_cv.

    En tu colección, a veces NO viene properties.cod_ine (properties puede ir vacío),
    pero sí viene cod_muni (p.ej. '12081'). Así que usamos lo que haya.
    """
    valid = set()

    cur = db["geo_municipios_cv"].find(
        {},  # <-- SIN filtro dataset
        {"cod_ine": 1, "cod_muni": 1, "properties.cod_ine": 1, "properties.cod_ine_mun": 1}
    )

    for d in cur:
        props = d.get("properties") or {}
        ine = (
            props.get("cod_ine")
            or props.get("cod_ine_mun")
            or d.get("cod_ine")
            or d.get("cod_muni")
        )
        if ine:
            valid.add(str(ine).zfill(5))

    return valid
def main():
    if not RENDA_URLS:
        print("RENDA: sin URL aún -> skip limpio")
        return

    db = get_mongo()
    col = db[COL]

    # ✅ filtro CV (esto te evita meter España entera)
    valid_ine = _load_valid_ine_cv(db)
    print("RENDA valid_ine loaded from geo_municipios_cv:", len(valid_ine))

    urls = [u.strip() for u in RENDA_URLS.split(",") if u.strip()]
    ind_contains = _norm(RENDA_INDICATOR_CONTAINS)

    total_rows_seen = 0
    total_rows_used = 0
    total_upserts = 0

    for url in urls:
        rows_seen_url = 0
        rows_used_url = 0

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

        # leemos primera fila para mapear columnas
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
        k_total = _find_key(keys, ["total", "valor"])

        print("RENDA cols picked:", {"muni": k_muni, "ind": k_ind, "periodo": k_periodo, "total": k_total})
        debug = os.getenv("RENDA_DEBUG", "0") == "1"
        reasons = {"no_ine":0, "not_cv":0, "no_ind":0, "ind_mismatch":0, "no_year":0, "no_val":0, "ok":0}
        examples = {k: [] for k in reasons.keys()}
        MAX_EX = 5
        if not k_muni or not k_ind or not k_periodo or not k_total:
            raise RuntimeError("RENDA: no detecto columnas clave. Keys: %s" % (keys[:50],))

        ops = []

        def push_doc(ine, y, ind_txt, val):
            nonlocal total_upserts, rows_used_url, total_rows_used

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
                res = col.bulk_write(ops, ordered=False)
                total_upserts += (res.upserted_count + res.modified_count)
                ops[:] = []

        def process_row(row):
            nonlocal rows_seen_url, total_rows_seen
            rows_seen_url += 1
            total_rows_seen += 1

            muni_raw = row.get(k_muni)
            ine = _ine5_from_municipio_text(muni_raw)
            if not ine:
                reasons["no_ine"] += 1
                if debug and len(examples["no_ine"]) < MAX_EX:
                    examples["no_ine"].append(repr(muni_raw)[:120])
                return

            if ine not in valid_ine:
                reasons["not_cv"] += 1
                if debug and len(examples["not_cv"]) < MAX_EX:
                    examples["not_cv"].append((ine, repr(muni_raw)[:80]))
                return

            ind = row.get(k_ind)
            if ind is None or str(ind).strip()=="":
                reasons["no_ind"] += 1
                return
            if ind_contains and (ind_contains not in _norm(ind)):
                reasons["ind_mismatch"] += 1
                if debug and len(examples["ind_mismatch"]) < MAX_EX:
                    examples["ind_mismatch"].append(str(ind)[:120])
                return

            per = row.get(k_periodo)
            m = re.search(r"\b(\d{4})\b", str(per))
            if not m:
                reasons["no_year"] += 1
                if debug and len(examples["no_year"]) < MAX_EX:
                    examples["no_year"].append(repr(per)[:80])
                return
            y = int(m.group(1))

            val = _parse_number_es(row.get(k_total))
            if val is None:
                reasons["no_val"] += 1
                if debug and len(examples["no_val"]) < MAX_EX:
                    examples["no_val"].append(repr(row.get(k_total))[:80])
                return

            reasons["ok"] += 1
            ind_txt = str(ind).strip()
            push_doc(ine, y, ind_txt, val)
        # primera fila + resto
        process_row(first)
        for row in reader:
            process_row(row)

        if ops:
            res = col.bulk_write(ops, ordered=False)
            total_upserts += (res.upserted_count + res.modified_count)

        print("RENDA OK:", url, "delimiter=", repr(delim), "rows_seen=", rows_seen_url, "rows_used=", rows_used_url)
        print("RENDA reasons:", reasons)
        if debug:
            print("RENDA examples:", examples)
    print("OK RENDA: total_rows_seen=%s rows_used=%s upserts~=%s -> %s" % (total_rows_seen, total_rows_used, total_upserts, COL))


if __name__ == "__main__":
    main()