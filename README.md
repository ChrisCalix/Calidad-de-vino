# Calidad de vino

Proyecto para predecir si un vino es **premium** (nota de calidad ≥ 7) a partir de sus
11 propiedades fisicoquímicas, con seguimiento de experimentos y registro de modelos en MLflow.

## Estado

Etapa 1: esqueleto del proyecto y servidor MLflow. El entrenamiento, la API, el drift y
Kubernetes llegan en etapas posteriores.

## Requisitos

- Python 3.12 (ver `.python-version`)
- Docker con Compose v2

## Levantar el entorno

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

Todas las versiones están fijadas con `==` y salen de `pip freeze` sobre un entorno real.

Comprobaciones rápidas:

```bash
ruff check src tests api
python -c "from src.wine import config; print(config.MODEL_URI)"
pytest
```

## Servidor MLflow

```bash
docker compose up -d --wait mlflow
curl -f http://localhost:5678/health
```

- UI: <http://localhost:5678>
- La **primera** vez el contenedor descarga e instala mlflow (~200 MB), así que puede tardar
  varios minutos según la red. Las siguientes arranca en segundos.
- La base SQLite y los artefactos viven en el volumen `mlflow_data`: sobreviven a
  `docker compose restart` y a `docker compose down`. Solo se borran con
  `docker compose down -v`.
- Los artefactos los sirve el propio servidor (`--artifacts-destination`), así que los
  clientes solo necesitan la URL, no acceso al disco.

Prueba de humo (crea un run en `wine-premium-dev` y lo lee de vuelta):

```bash
MLFLOW_TRACKING_URI=http://localhost:5678 python scripts/mlflow_smoke.py
```

Desde otro contenedor de la misma red de compose la URL es `http://mlflow:5000`; desde un
pod de Kubernetes en Docker Desktop, `http://host.docker.internal:5678`.

## Estructura

```
src/wine/
  config.py     contratos: SEED, FEATURES, nombres de experimento/modelo, aliases, MODEL_URI
  data/         carga y preparación de datos
  train/        entrenamiento y registro de modelos
  drift/        detección de drift
api/            servicio FastAPI de predicción
ui/             interfaz
k8s/            manifiestos de Kubernetes
scripts/        utilidades (mlflow_smoke.py)
experiments/    configuraciones de experimentos
tests/          pruebas
data/raw/       datos crudos (no versionados)
data/processed/ datos procesados
reports/        reportes generados
docs/           guion de demo, defensa y evidencias
```

## Documentación

- [docs/MLFLOW_DEMO.md](docs/MLFLOW_DEMO.md): guion para mostrar la UI de MLflow en vivo.
- [docs/DEFENSA.md](docs/DEFENSA.md): preguntas de defensa y sus respuestas.
- [docs/evidence/](docs/evidence/): salidas guardadas de las verificaciones.
