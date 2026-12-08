"""Prueba de humo del servidor MLflow.

Crea (o reutiliza) el experimento de desarrollo, registra un run con un
parámetro, una métrica y un artefacto, y lo lee de vuelta desde el servidor.

Uso:
    MLFLOW_TRACKING_URI=http://localhost:5678 python scripts/mlflow_smoke.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import mlflow
from mlflow.tracking import MlflowClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wine import config

PARAM = ("smoke_param", "hola")
METRIC = ("smoke_metric", 0.5)
ARTIFACT_NAME = "smoke.txt"
ARTIFACT_TEXT = "artefacto de humo\n"


def main() -> int:
    mlflow.set_tracking_uri(config.MLFLOW_TRACKING_URI)
    print(f"tracking uri : {mlflow.get_tracking_uri()}")

    experiment = mlflow.set_experiment(config.EXPERIMENT_SMOKE)
    print(f"experimento  : {experiment.name} (id={experiment.experiment_id})")

    with mlflow.start_run(run_name="smoke") as run:
        mlflow.log_param(*PARAM)
        mlflow.log_metric(*METRIC)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ARTIFACT_NAME
            path.write_text(ARTIFACT_TEXT, encoding="utf-8")
            mlflow.log_artifact(str(path))
        run_id = run.info.run_id
    print(f"run escrito  : {run_id}")

    # Lectura de vuelta: todo viene del servidor, nada del disco local.
    client = MlflowClient()
    leido = client.get_run(run_id)
    artefactos = [a.path for a in client.list_artifacts(run_id)]
    with tempfile.TemporaryDirectory() as tmp:
        local = client.download_artifacts(run_id, ARTIFACT_NAME, tmp)
        contenido = Path(local).read_text(encoding="utf-8")

    print(f"param leído  : {leido.data.params}")
    print(f"métrica leída: {leido.data.metrics}")
    print(f"artefactos   : {artefactos}")
    print(f"artifact uri : {leido.info.artifact_uri}")

    assert leido.data.params[PARAM[0]] == PARAM[1]
    assert leido.data.metrics[METRIC[0]] == METRIC[1]
    assert ARTIFACT_NAME in artefactos
    assert contenido == ARTIFACT_TEXT

    total = len(client.search_runs([experiment.experiment_id]))
    print(f"runs en {experiment.name}: {total}")
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
