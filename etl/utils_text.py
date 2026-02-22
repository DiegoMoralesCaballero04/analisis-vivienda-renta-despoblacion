# -*- coding: utf-8 -*-

import re
import unicodedata
import pandas as pd

def fix_mojibake_value(x):
    if x is None:
        return x
    if not isinstance(x, str):
        x = str(x)
    s = x
    if any(t in s for t in ("Ã", "â", "\uFFFD")):
        for a, b in (("latin-1", "utf-8"), ("cp1252", "utf-8")):
            try:
                s2 = s.encode(a).decode(b)
                if s2 != s:
                    s = s2
            except Exception:
                pass
    repl = {
        "â€™": "’",
        "â€˜": "‘",
        "â€œ": "“",
        "â€�": "”",
        "â€“": "–",
        "â€”": "—",
        "Â·": "·",
        "Âº": "º",
        "Âª": "ª",
        "Â ": " ",
    }
    for k, v in repl.items():
        if k in s:
            s = s.replace(k, v)
    return s

def fix_mojibake_df(df):
    for c in df.columns:
        if df[c].dtype == "object":
            df[c] = df[c].map(fix_mojibake_value)
    return df

def norm_cod_ine(x):
    if x is None:
        return None
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    s = "".join(ch for ch in s if ch.isdigit())
    return s.zfill(5) if s else None

def norm_name(s):
    if s is None:
        return ""
    s = str(s).strip().lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("/", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s