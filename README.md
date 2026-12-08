# Calidad de vino

Proyecto para predecir si un vino es **premium** (nota de calidad ≥ 7) a partir de sus
11 propiedades fisicoquímicas, con seguimiento de experimentos y registro de modelos en MLflow.

## Estado

Etapa 5: además de la API en Kubernetes (2 réplicas, balanceo, autorreparación y HPA), el
clúster sirve una **interfaz web** en <http://localhost:8081> para predecir y para probar y
monitorear el balanceador, la autorreparación y el autoescalado sin usar la terminal.
`scripts/k8s_up.sh` lo despliega todo; antes hacen falta MLflow arriba con el alias
`champion` (etapa 2) y la imagen `wine-api:local` (etapa 3). El drift llega en una etapa
posterior.

## Requisitos

- Python 3.14 (ver `.python-version`)
- Docker con Compose v2
- Docker Desktop con Kubernetes activado (contexto `docker-desktop`) y `kubectl`

## Levantar el entorno

```bash
python3.14 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

Todas las versiones están fijadas con `==` y salen de `pip freeze` sobre un entorno real.

Comprobaciones rápidas:

```bash
make lint
PYTHONPATH=src python -c "from wine import config; print(config.MODEL_URI)"
make test
```

Los comandos `make` usan `.venv/bin/python` y ya fijan `PYTHONPATH=src` y
`MLFLOW_TRACKING_URI=http://localhost:5678`.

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

## Datos, entrenamiento y registro

Con el servidor MLflow arriba, en este orden:

```bash
make data      # descarga los dos CSV de UCI y verifica su SHA-256
make etl       # valida, deduplica, crea premium y genera los 4 conjuntos
make sweep     # 9 runs en wine-premium: 3 variantes x 3 combinaciones
make register  # una versión por variante; asigna champion y challenger
make versions  # lista versiones con alias, run y métrica
make promote   # challenger pasa a champion (y el champion anterior a challenger)
```

- Se entrena solo con tintos; los blancos quedan en `monitor_red_white.csv` como lote de
  drift. Detalle de filas y tasas en [data/DATA_CARD.md](data/DATA_CARD.md).
- Las variantes y sus hiperparámetros están en `experiments/sweep.yaml`.
- Un solo run: `PYTHONPATH=src python -m wine.train.train --family random_forest --param n_estimators=200`.
  Con `--no-log` calcula las métricas sin escribir en MLflow.
- `make sweep` añade 9 runs cada vez que se ejecuta.
- Los modelos se guardan con `mlflow.sklearn.log_model` en formato skops; no hay pickle ni
  joblib en el repositorio.

## API

Con el servidor MLflow arriba y el alias `champion` asignado:

```bash
docker compose up -d --build
curl -f http://localhost:8000/ready
curl -s -X POST http://localhost:8000/predict -H 'content-type: application/json' -d @docs/examples/red_wine.json
curl -s http://localhost:8000/model-info
```

| Endpoint | Respuesta |
| --- | --- |
| `GET /health` | 200 si el proceso vive |
| `GET /ready` | 200 con el modelo cargado; 503 con el motivo si no |
| `GET /model-info` | nombre, versión, alias, `run_id`, `loaded_at`, `served_by` |
| `POST /predict` | por registro `premium` y `probability_premium`, más versión, alias, `run_id` y `served_by` |

- La imagen `wine-api:local` no contiene el modelo: lo descarga al arrancar según
  `MODEL_URI` y `MLFLOW_TRACKING_URI`.
- Cambiar de versión sin reconstruir: `make promote && docker compose restart api`.
- La primera construcción instala todas las dependencias y puede tardar unos 10 minutos.
- Sin Docker: `PYTHONPATH=src MLFLOW_TRACKING_URI=http://localhost:5678 uvicorn api.main:app --port 8000`.
- Cuerpos de ejemplo en [docs/examples/](docs/examples/); documentación interactiva en
  <http://localhost:8000/docs>.

## Kubernetes

Con MLflow arriba, el alias `champion` asignado y la imagen construida
(`docker compose build api`):

```bash
scripts/k8s_up.sh                       # metrics-server, namespace, API, Service y HPA
curl -s http://localhost:8080/model-info
scripts/demo_k8s.sh balanceo            # 20 peticiones repartidas entre pods
scripts/demo_k8s.sh autorreparacion     # borra un pod bajo tráfico: 0 peticiones fallidas
scripts/demo_k8s.sh escalado            # 2 -> 4 -> 2 con kubectl scale
scripts/demo_hpa.sh                     # carga, subida del HPA y vuelta al mínimo
```

- Namespace `wine-mlops`, Deployment y Service `wine-api`. Desde el host:
  <http://localhost:8080>; desde otros pods:
  `http://wine-api.wine-mlops.svc.cluster.local:8080`.
- Cada script termina con `RESULTADO: OK` o `RESULTADO: FALLA` y guarda su salida en
  `docs/evidence/04_*.txt`.
- El orden de la demostración, los tiempos y qué hacer si algo falla están en
  [docs/K8S_DEMO.md](docs/K8S_DEMO.md).

## Interfaz web

`scripts/k8s_up.sh` construye y despliega también `wine-monitor` y la UI. Todo corre dentro
del clúster; el navegador solo habla con el nginx de la UI:

| Ruta | Destino dentro del clúster | Para qué |
| --- | --- | --- |
| `http://localhost:8081/` | pods `wine-ui` (nginx sin privilegios) | la página |
| `/api/…` | Service `wine-api:8080` | predicciones (`/predict`, `/model-info`) |
| `/monitor/…` | Service `wine-monitor:8000` (ClusterIP) | estado y acciones del clúster |

- Pestañas **Predicción**, **Balanceador** (reparto por pod, tráfico continuo, eliminar un
  pod) y **Autoescalado** (HPA en vivo, carga, escalado manual, eventos).
- La **consola de ejecución** de la parte inferior muestra, para cada acción, la petición
  HTTP del navegador, las llamadas a la API de Kubernetes que hizo `wine-monitor` y el
  comando `kubectl` equivalente, copiable. «Descargar» guarda la sesión como JSON.
- `wine-monitor` (FastAPI, [monitor/main.py](monitor/main.py)) usa una ServiceAccount con un
  Role limitado al namespace `wine-mlops` ([k8s/monitor/rbac.yaml](k8s/monitor/rbac.yaml)).
  No lleva login y por eso no se publica fuera del clúster.
- Pruebas: `make test` (incluye `tests/test_monitor.py`) y `make test-ui`
  (`node --test`; si no hay Node local usa la imagen `node:24-alpine`).
- Desarrollo de la UI sin reconstruir la imagen: `python ui/dev_server.py` (ver su cabecera).
- Guion de la demostración: [docs/UI_DEMO.md](docs/UI_DEMO.md).

## Estructura

```
src/wine/
  config.py     contratos: SEED, FEATURES, nombres de experimento/modelo, aliases, MODEL_URI
  data/         carga y preparación de datos
  train/        entrenamiento y registro de modelos
  drift/        detección de drift
api/            servicio FastAPI de predicción
monitor/        wine-monitor: estado y acciones del clúster para la UI (FastAPI)
ui/             interfaz: static/ (HTML, CSS, módulos ES), nginx.conf, Dockerfile, tests/
k8s/            manifiestos: base/, hpa/, metrics-server/, load/ (Job de carga), monitor/ y ui/
scripts/        k8s_up.sh, demo_k8s.sh, demo_hpa.sh, k8s_load.sh y mlflow_smoke.py
experiments/    configuraciones de experimentos
tests/          pruebas
data/raw/       datos crudos (no versionados)
data/processed/ checksums y estadísticas del ETL (los CSV procesados no se versionan)
reports/        reportes generados
docs/           guion de demo, defensa y evidencias
```

## Documentación

- [docs/MLFLOW_DEMO.md](docs/MLFLOW_DEMO.md): guion para mostrar la UI de MLflow en vivo.
- [docs/K8S_DEMO.md](docs/K8S_DEMO.md): orden y tiempos de la demostración en Kubernetes.
- [docs/UI_DEMO.md](docs/UI_DEMO.md): la misma demostración desde la interfaz web.
- [docs/DEFENSA.md](docs/DEFENSA.md): preguntas de defensa y sus respuestas.
- [docs/evidence/](docs/evidence/): salidas guardadas de las verificaciones.
