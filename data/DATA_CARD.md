# Data card — Wine Quality (UCI id 186)

Cifras tomadas de la ejecución real de `python -m wine.data.etl` del 2026-12-08
(salida completa en `docs/evidence/02_1_etl.txt` y en `data/processed/etl_stats.json`).

## Origen

- Fuente: UCI Machine Learning Repository, dataset 186, *Wine Quality*
  (Cortez et al., 2009). Vinos *vinho verde* portugueses.
- Archivos: `winequality-red.csv` y `winequality-white.csv`, separados por `;`.
- Se descargan con `make data` a `data/raw/` (no versionado) y se verifican contra los
  SHA-256 de `data/processed/checksums.json`:

| Archivo | SHA-256 |
| --- | --- |
| `winequality-red.csv` | `4a402cf041b025d4566d954c3b9ba8635a3a8a01e039005d97d6a710278cf05e` |
| `winequality-white.csv` | `76c3f809815c17c07212622f776311faeb31e87610d52c26d87d6e361b169836` |

## Variables

11 propiedades fisicoquímicas numéricas, en este orden: `fixed_acidity`,
`volatile_acidity`, `citric_acid`, `residual_sugar`, `chlorides`, `free_sulfur_dioxide`,
`total_sulfur_dioxide`, `density`, `ph`, `sulphates`, `alcohol`.

- `quality`: nota sensorial entera de 0 a 10.
- `premium`: objetivo binario, 1 si `quality >= 7`.
- El tipo de vino no es una variable del modelo.

## Limpieza

Orden del ETL: renombrar a snake_case, validar (columnas, tipos, nulos, rangos),
deduplicar por las 11 variables, crear `premium` y, al final, dividir.

| | Filas crudas | Duplicados eliminados | Filas limpias | Premium | Tasa premium |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tintos | 1.599 | 240 | 1.359 | 184 | 13,54 % |
| Blancos | 4.898 | 937 | 3.961 | 825 | 20,83 % |
| Total | 6.497 | 1.177 | 5.320 | 1.009 | 18,97 % |

No hay valores nulos ni fuera de rango en los archivos originales.

## Conjuntos generados

Solo los tintos se dividen, estratificando por `premium` con `SEED = 42`. Primero se aparta
el 15 % como `monitor_green`; del resto, el 20 % va a test.

| Archivo | Origen | Filas | Premium | Tasa premium | Uso |
| --- | --- | ---: | ---: | ---: | --- |
| `train.csv` | Tintos | 924 | 125 | 13,53 % | Entrenamiento y validación cruzada |
| `test.csv` | Tintos | 231 | 31 | 13,42 % | Evaluación final |
| `monitor_green.csv` | Tintos | 204 | 28 | 13,73 % | Lote sin drift (etapa 6) |
| `monitor_red_white.csv` | Blancos | 3.961 | 825 | 20,83 % | Lote con drift (etapa 6) |

Solapamiento de filas entre train, test y `monitor_green`: 0 en los tres cruces.

## Limitaciones

- Clase minoritaria pequeña: test tiene 31 vinos premium, así que las métricas de esa clase
  tienen una varianza alta.
- `quality` es la mediana de catadores humanos: es una etiqueta subjetiva.
- Un solo origen geográfico y años 2004-2007; no representa otros vinos.
- Los CSV procesados no se versionan: se regeneran de forma determinista con
  `make data && make etl`.
