"""Carga el modelo que sirve la API desde el Model Registry de MLflow.

`MODEL_URI` y `MLFLOW_TRACKING_URI` llegan por entorno (los lee `wine.config`). El alias
se resuelve primero a un número de versión y se carga esa versión concreta: así la
versión que informa `/model-info` es exactamente la que está en memoria, aunque alguien
mueva el alias mientras se descarga el modelo.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from wine import config

TAG_THRESHOLD = "decision_threshold"
_MODELS_PREFIX = "models:/"


class ModelLoadError(RuntimeError):
    """No se pudo cargar el modelo; el mensaje dice por qué."""


@dataclass(frozen=True)
class LoadedModel:
    """Un modelo en memoria junto con su identidad en el Registry."""

    estimator: Any
    name: str
    version: str
    alias: str | None
    run_id: str
    decision_threshold: float
    loaded_at: datetime

    def predict_proba_premium(self, features: pd.DataFrame) -> list[float]:
        """Probabilidad de la clase premium (1) para cada fila."""
        classes = list(self.estimator.classes_)
        probabilities = self.estimator.predict_proba(features)[:, classes.index(1)]
        return [float(p) for p in probabilities]


def parse_model_uri(uri: str) -> tuple[str, str | None, str | None]:
    """Descompone `models:/<nombre>@<alias>` o `models:/<nombre>/<versión>`.

    Devuelve (nombre, alias, versión); alias o versión es None según la forma.
    """
    if not uri.startswith(_MODELS_PREFIX):
        raise ModelLoadError(f"MODEL_URI debe empezar por '{_MODELS_PREFIX}': {uri!r}")
    rest = uri[len(_MODELS_PREFIX) :]
    if "@" in rest:
        name, alias = rest.split("@", 1)
        if name and alias:
            return name, alias, None
    elif "/" in rest:
        name, version = rest.split("/", 1)
        if name and version.isdigit():
            return name, None, version
    raise ModelLoadError(
        f"MODEL_URI debe ser 'models:/<nombre>@<alias>' o 'models:/<nombre>/<versión>': {uri!r}"
    )


def load_model() -> LoadedModel:
    """Resuelve MODEL_URI en el Registry y carga esa versión con mlflow.pyfunc."""
    # Si MLflow no responde, falla en segundos en vez de reintentar durante minutos;
    # el reintento lo hace el bucle de arranque de la API.
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_TIMEOUT", "10")
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "1")

    # mlflow tarda en importarse; hacerlo aquí deja que /health responda antes.
    import mlflow
    from mlflow import MlflowClient

    name, alias, version = parse_model_uri(config.MODEL_URI)
    mlflow.set_tracking_uri(config.MLFLOW_TRACKING_URI)
    client = MlflowClient()

    if alias is not None:
        model_version = client.get_model_version_by_alias(name, alias)
    else:
        model_version = client.get_model_version(name, version)

    threshold = model_version.tags.get(TAG_THRESHOLD)
    if threshold is None:
        raise ModelLoadError(
            f"La versión {model_version.version} de '{name}' no tiene el tag '{TAG_THRESHOLD}'."
        )

    pyfunc_model = mlflow.pyfunc.load_model(f"{_MODELS_PREFIX}{name}/{model_version.version}")
    # pyfunc.predict solo devuelve la clase; la probabilidad sale del pipeline de sklearn.
    estimator = pyfunc_model.get_raw_model()
    if not hasattr(estimator, "predict_proba"):
        raise ModelLoadError(f"El modelo {type(estimator).__name__} no expone predict_proba.")

    return LoadedModel(
        estimator=estimator,
        name=name,
        version=str(model_version.version),
        alias=alias,
        run_id=str(model_version.run_id),
        decision_threshold=float(threshold),
        loaded_at=datetime.now(UTC),
    )
