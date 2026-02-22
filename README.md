# 🏘️ Vivienda, renta y despoblación  
### Análisis territorial para la Conselleria de Vivienda (Comunitat Valenciana)

---

## 📌 Objetivo del proyecto

La Conselleria de Vivienda de la Comunitat Valenciana solicita un análisis de datos con el objetivo de:

- Detectar municipios con **riesgo de despoblación**
- Identificar posibles casos de **superpoblación o presión urbana**
- Analizar la relación entre:
  - Evolución poblacional
  - Renta media
  - Estructura de edad
  - Vivienda y licencias de construcción
- Generar información útil para:
  - Planificación territorial
  - Inversión pública
  - Identificación de zonas tensionadas
  - Estrategias contra la despoblación

---

## 🗂️ Fuentes de datos

El proyecto integra múltiples fuentes oficiales:

### 📊 Portal Estadístico GVA (PEGV)
- Población por municipio
- Renta media
- Edad media
- Evolución demográfica

### 🏠 Datos Abiertos GVA (CKAN)
- Número de viviendas
- Precios medios
- Licencias de obra
- Actividad constructiva

### 🗺️ IDEV / WFS (geodatos municipales)
- Geometrías municipales
- Códigos INE
- Estructuras territoriales (comarcas y ámbitos)

---

## ⚙️ Arquitectura técnica

El proyecto se ha desarrollado siguiendo un enfoque de **Sistemas de Big Data (SBD)** con pipeline completo:

### 🔹 1) ETL (Python)
- Extracción de datasets oficiales (INE / CKAN / PEGV / WFS)
- Limpieza y normalización (especialmente códigos INE)
- Integración por municipio
- Enriquecimientos (p. ej. salud/zonas básicas)
- Cálculo de indicadores
- Export para consumo en Power BI

Librerías principales:
- `pandas`, `numpy`
- `requests`, `beautifulsoup4`, `lxml`
- `shapely`, `pyproj`
- `pymongo`

### 🔹 2) Persistencia (MongoDB)
MongoDB actúa como **almacén intermedio y de trabajo**, guardando:
- **Datos raw** (ingestas)
- **Datos geográficos procesados** (GeoJSON)
- **Tablas/colecciones enriquecidas** a nivel municipio

Colecciones típicas (orientativas):
- `raw_*` (p. ej. `raw_wfs`, `raw_riesgo_despoblacion`, `raw_poblacion_municipal`, `raw_renda_municipal`, etc.)
- `geo_municipios_cv` (geometrías municipales CV en GeoJSON)
- `municipios_enriched` / `indicadores_municipales` (enriquecidos por municipio)

> Nota: la integración se apoya en el cruce por **cod_ine / cod_muni** para unificar todas las fuentes.

### 🔹 3) Auditoría (PostgreSQL)
El proyecto incluye una **base de datos de auditoría** (servicio `audit-db`) para registrar trazabilidad del pipeline:
- ejecuciones de jobs
- métricas (filas, upserts, tiempos)
- estado OK/ERROR por etapa

> Aunque el grueso del dato analítico vive en Mongo + CSV de salida, la auditoría permite seguir el “qué pasó” y “cuándo” en cada ejecución.

### 🔹 4) Visualización (Power BI)
- Dashboard con mapas coropléticos e indicadores por municipio/comarca
- Comparativas y evolución temporal
- Filtros por comarca, rango de población y nivel de riesgo

---

## 📐 Indicadores calculados

Para detectar riesgo de despoblación se han construido indicadores como:

### 👴 Índice de envejecimiento
Índice = Población > 65 / Población < 16

Permite detectar municipios con estructura demográfica envejecida.

### 📉 Evolución poblacional
- Variación porcentual en los últimos años
- Tendencia positiva/negativa
- Municipios en regresión sostenida

### 💶 Renta media
- Comparativa entre municipios
- Comparativa por comarcas
- Relación con dinámica demográfica

### 🏗️ Presión urbanística
- Viviendas por habitante
- Licencias nuevas
- Incremento de precios
- Señales de zonas tensionadas

---

## 📊 Visualización (Power BI)

Se ha construido un dashboard interactivo con:

### 🗺️ Mapas coropléticos
- Riesgo de despoblación
- Índice de envejecimiento
- Renta media
- Evolución demográfica

### 📈 Gráficos comparativos
- Evolución temporal por municipio
- Comparativa entre comarcas
- Relación renta–despoblación

### 📌 Filtros interactivos
- Por comarca
- Por rango de población
- Por nivel de riesgo

---

## 🔎 Resultados principales

### 🛑 Municipios en riesgo de despoblación
Características detectadas:
- Pérdida sostenida de población
- Alto índice de envejecimiento
- Renta media baja
- Baja actividad constructiva

Generalmente concentrados en zonas interiores y rurales.

### ⚠️ Municipios con presión o superpoblación
Características:
- Crecimiento acelerado
- Alta densidad
- Incremento de precios
- Elevada construcción

Zonas con riesgo de tensión en vivienda.

---

## 🏛️ Aplicaciones para la Conselleria

Este proyecto permite:
- Priorizar inversión pública
- Definir políticas contra la despoblación
- Detectar zonas tensionadas de vivienda
- Planificar infraestructuras
- Evaluar impacto territorial con base empírica

---

## 🧠 Conclusiones

1. Existe una relación clara entre:
   - Alto envejecimiento
   - Renta baja
   - Despoblación progresiva

2. Las zonas con crecimiento intenso presentan:
   - Mayor actividad económica
   - Presión en vivienda
   - Riesgo de desigualdad territorial

3. El análisis integrado permite una visión territorial completa y basada en datos.

---

## 🛠️ Tecnologías utilizadas

- Python (ETL)
- MongoDB (almacén intermedio / colecciones raw + procesadas)
- PostgreSQL (base de auditoría del pipeline: `audit-db`)
- Power BI (dashboard)
- Docker / Docker Compose (entorno reproducible)
- Scripts automatizados (jobs de ingesta, transformación, enriquecimiento y export)

---

## ▶️ Cómo lanzarlo (Docker Compose)

### 1) Arrancar los servicios
Desde la raíz del proyecto:

```bash
docker compose up -d
docker compose ps

## 🧩 Servicios esperados (orientativo)

- **mongo** (MongoDB)
- **mongo-express** (UI web)
- **audit-db** (PostgreSQL de auditoría)
- **dw-db** (PostgreSQL datawarehouse / staging, si aplica)
- **etl-runner** (contenedor para ejecutar el pipeline)
- **mongo-audit** (watcher/servicio auxiliar de auditoría, si está habilitado)

---

## ▶️ 2) Ejecutar el ETL completo

Ejecuta el pipeline en el contenedor `etl-runner`:

```bash
docker compose run --rm etl-runner

Esto lanza secuencialmente (ejemplo típico):

- Ingesta WFS (municipios)
- Transformación WKT → GeoJSON
- Descubrimiento CKAN / PEGV
- Ingesta de datasets (población, renta, edades, riesgo despoblación, salud, etc.)
- Enriquecimiento por municipio (zonas de salud, etc.)
- Construcción de la salida final para Power BI

---

## 📦 3) Salida para Power BI

El ETL genera un fichero final de consumo (ejemplo):

```text
/app/output/powerbi_fact_municipio__OK__utf8sig.csv

## 🔍 Accesos útiles

### MongoDB (local)
- **Host:** `localhost`
- **Puerto:** `27017`
- **Mongo Express:** http://localhost:8081

### PostgreSQL Auditoría (`audit-db`)
- **Host:** `localhost`
- **Puerto:** `5432`

### PostgreSQL DW (`dw-db`) (si aplica)
- **Host:** `localhost`
- **Puerto:** `5433`

---

## 🧪 Verificación rápida

Después de ejecutar el ETL:

- Comprueba en los logs que cada etapa termina en **`[OK]`**
- Verifica conteos clave (ejemplo típico):
  - `geo_municipios_cv` ≈ **542** municipios
  - Export final `powerbi_fact_municipio...csv` con **542** filas (1 por municipio)

---

## 🧾 Notas sobre auditoría y trazabilidad

- MongoDB almacena **raw + procesado**, permitiendo re-procesar sin repetir descargas.
- PostgreSQL `audit-db` guarda la **traza de ejecución** (duración, filas tratadas, estado), lo cual facilita la depuración, reproducibilidad y reporting del pipeline.