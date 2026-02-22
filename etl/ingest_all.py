# etl/ingest_all.py
# Uso: python -m etl.ingest_all

import os
import sys
import time
import subprocess


MODULES = [
    "etl.ingest_wfs_csv",
    "etl.transform_wkt_to_geojson",

    "etl.ingest_dadesobertes_ckan",
    "etl.ingest_mapa_sanitari",
    "etl.ingest_pegv_links",
    "etl.ingest_bdb_links",

    "etl.ingest_wfs_zonas_salud",
    "etl.enrich_municipios_salud",

    "etl.ingest_riesgo_despoblacion_csv",
    "etl.ingest_poblacion_municipal",
    "etl.ingest_renda_municipal",
    "etl.ingest_poblacion_edades_municipal",

    "etl.build_powerbi_fact_municipio",
]


def _run(modname: str, stop_on_fail=True) -> bool:
    """
    Ejecuta cada módulo con `python -m <mod>` en un proceso aparte.
    Esto hace que al terminar el módulo se libere toda la RAM del proceso.
    """
    cmd = [sys.executable, "-m", modname]

    print(f"[RUN]  {' '.join(cmd)}")
    t0 = time.time()

    try:
        env = os.environ.copy()

        rc = subprocess.call(cmd, env=env)

    except KeyboardInterrupt:
        print(f"[ABORT] Interrumpido por el usuario en {modname}")
        raise
    except Exception as e:
        print(f"[FAIL] {modname} -> {type(e).__name__}: {e}")
        if stop_on_fail:
            sys.exit(1)
        return False

    dt = time.time() - t0

    if rc == 0:
        print(f"[OK]   {modname} ({dt:.1f}s)")
        return True

    print(f"[FAIL] {modname} exit_code={rc} ({dt:.1f}s)")
    if stop_on_fail:
        sys.exit(rc)
    return False


def main():
    stop_on_fail = True

    for mod in MODULES:
        _run(mod, stop_on_fail=stop_on_fail)


if __name__ == "__main__":
    main()