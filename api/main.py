"""API de predicción de vino premium.

Arranque local (con el servidor MLflow arriba):
    PYTHONPATH=src MLFLOW_TRACKING_URI=http://localhost:5678 uvicorn api.main:app --port 8000

El modelo se carga en un hilo aparte al arrancar. Si MLflow no responde, el proceso
sigue vivo, `/ready` devuelve 503 con el motivo y la carga se reintenta sola.
"""

from __future__ import annotations

import logging
import socket
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from api.model_loader import LoadedModel, load_model
from api.schemas import ModelInfo, Prediction, PredictRequest, PredictResponse
from wine import config

logger = logging.getLogger("uvicorn.error")

# Segundos entre intentos de carga mientras el modelo no esté disponible.
RETRY_SECONDS = 5.0
REASON_LOADING = "El modelo todavía se está cargando."

Loader = Callable[[], LoadedModel]


class ModelState:
    """Modelo cargado (o el motivo de que no lo esté), compartido entre hilos."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model: LoadedModel | None = None
        self._reason = REASON_LOADING

    def set_model(self, model: LoadedModel) -> None:
        with self._lock:
            self._model = model

    def set_error(self, reason: str) -> None:
        with self._lock:
            self._reason = reason

    def snapshot(self) -> tuple[LoadedModel | None, str]:
        with self._lock:
            return self._model, self._reason


def _load_until_ready(
    state: ModelState, loader: Loader, stop: threading.Event, retry_seconds: float
) -> None:
    """Intenta cargar el modelo hasta lograrlo; ningún fallo sale de este hilo."""
    while not stop.is_set():
        try:
            model = loader()
        except Exception as error:  # noqa: BLE001 - cualquier fallo se informa en /ready
            reason = f"{type(error).__name__}: {error}"
            state.set_error(reason)
            logger.warning("No se pudo cargar el modelo (%s); reintento en %ss", reason, retry_seconds)
            stop.wait(retry_seconds)
        else:
            state.set_model(model)
            logger.info("Modelo %s versión %s cargado", model.name, model.version)
            return


def create_app(loader: Loader = load_model, retry_seconds: float = RETRY_SECONDS) -> FastAPI:
    """Construye la aplicación; `loader` se sustituye en las pruebas."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop = threading.Event()
        thread = threading.Thread(
            target=_load_until_ready,
            args=(app.state.model_state, loader, stop, retry_seconds),
            name="model-loader",
            daemon=True,
        )
        thread.start()
        yield
        stop.set()

    app = FastAPI(title="Wine premium API", lifespan=lifespan)
    app.state.model_state = ModelState()
    served_by = socket.gethostname()

    def require_model(request: Request) -> LoadedModel:
        model, reason = request.app.state.model_state.snapshot()
        if model is None:
            raise HTTPException(status_code=503, detail=reason)
        return model

    @app.get("/health")
    def health() -> dict[str, str]:
        """Liveness: el proceso responde, con o sin modelo."""
        return {"status": "ok"}

    @app.get("/ready")
    def ready(request: Request) -> JSONResponse:
        """Readiness: 200 solo si hay un modelo cargado."""
        model, reason = request.app.state.model_state.snapshot()
        if model is None:
            return JSONResponse(status_code=503, content={"status": "not_ready", "reason": reason})
        return JSONResponse(content={"status": "ready"})

    @app.get("/model-info")
    def model_info(request: Request) -> ModelInfo:
        model = require_model(request)
        return ModelInfo(
            model_name=model.name,
            model_version=model.version,
            model_alias=model.alias,
            run_id=model.run_id,
            loaded_at=model.loaded_at,
            served_by=served_by,
        )

    @app.post("/predict")
    def predict(body: PredictRequest, request: Request) -> PredictResponse:
        model = require_model(request)
        features = pd.DataFrame(
            [record.model_dump() for record in body.records], columns=config.FEATURES
        )
        probabilities = model.predict_proba_premium(features)
        return PredictResponse(
            predictions=[
                Prediction(
                    premium=int(probability >= model.decision_threshold),
                    probability_premium=probability,
                )
                for probability in probabilities
            ],
            model_version=model.version,
            model_alias=model.alias,
            run_id=model.run_id,
            served_by=served_by,
        )

    return app


app = create_app()
