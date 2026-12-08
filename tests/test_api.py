"""Pruebas de la API con un modelo simulado: no necesitan servidor MLflow."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api import schemas
from api.main import REASON_LOADING, Loader, create_app
from api.model_loader import LoadedModel, ModelLoadError, parse_model_uri
from wine import config
from wine.data.schema import RANGES

RUN_ID = "0123456789abcdef0123456789abcdef"
ALCOHOL_PREMIUM = 12.0

RECORD: dict[str, float] = {
    "fixed_acidity": 7.4,
    "volatile_acidity": 0.7,
    "citric_acid": 0.0,
    "residual_sugar": 1.9,
    "chlorides": 0.076,
    "free_sulfur_dioxide": 11.0,
    "total_sulfur_dioxide": 34.0,
    "density": 0.9978,
    "ph": 3.51,
    "sulphates": 0.56,
    "alcohol": 9.4,
}


class FakeEstimator:
    """Probabilidad de premium 0.9 si alcohol >= 12 y 0.2 en otro caso."""

    classes_ = np.array([0, 1])

    def predict_proba(self, features: pd.DataFrame) -> np.ndarray:
        assert list(features.columns) == config.FEATURES
        premium = np.where(features["alcohol"] >= ALCOHOL_PREMIUM, 0.9, 0.2)
        return np.column_stack([1 - premium, premium])


def fake_loader(threshold: float = 0.5) -> Loader:
    def load() -> LoadedModel:
        return LoadedModel(
            estimator=FakeEstimator(),
            name=config.MODEL_NAME,
            version="7",
            alias=config.ALIAS_CHAMPION,
            run_id=RUN_ID,
            decision_threshold=threshold,
            loaded_at=datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
        )

    return load


def failing_loader() -> LoadedModel:
    raise ConnectionError("MLflow no responde en http://mlflow:5000")


def wait_until(client: TestClient, condition, timeout: float = 5.0) -> None:
    """La carga ocurre en otro hilo: espera a que /ready cumpla la condición."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition(client.get("/ready")):
            return
        time.sleep(0.01)
    raise AssertionError("/ready no llegó al estado esperado a tiempo")


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(loader=fake_loader())) as test_client:
        wait_until(test_client, lambda response: response.status_code == 200)
        yield test_client


@pytest.fixture
def client_without_model() -> Iterator[TestClient]:
    with TestClient(create_app(loader=failing_loader, retry_seconds=0.01)) as test_client:
        wait_until(test_client, lambda response: response.json().get("reason") != REASON_LOADING)
        yield test_client


# --- Con modelo -------------------------------------------------------------


def test_health_responde_200(client: TestClient):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_responde_200_con_modelo(client: TestClient):
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_model_info_describe_la_version_cargada(client: TestClient):
    response = client.get("/model-info")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "model_name",
        "model_version",
        "model_alias",
        "run_id",
        "loaded_at",
        "served_by",
    }
    assert body["model_name"] == config.MODEL_NAME
    assert body["model_version"] == "7"
    assert body["model_alias"] == config.ALIAS_CHAMPION
    assert body["run_id"] == RUN_ID
    assert datetime.fromisoformat(body["loaded_at"]) == datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    assert body["served_by"]


def test_predict_devuelve_una_prediccion_por_registro(client: TestClient):
    records = [RECORD, {**RECORD, "alcohol": 13.0}]
    response = client.post("/predict", json={"records": records})
    assert response.status_code == 200
    body = response.json()
    assert body["predictions"] == [
        {"premium": 0, "probability_premium": pytest.approx(0.2)},
        {"premium": 1, "probability_premium": pytest.approx(0.9)},
    ]
    assert body["model_version"] == "7"
    assert body["model_alias"] == config.ALIAS_CHAMPION
    assert body["run_id"] == RUN_ID
    assert body["served_by"] == client.get("/model-info").json()["served_by"]


def test_predict_aplica_el_umbral_de_la_version():
    """Con umbral 0.95, una probabilidad de 0.9 ya no es premium."""
    with TestClient(create_app(loader=fake_loader(threshold=0.95))) as test_client:
        wait_until(test_client, lambda response: response.status_code == 200)
        response = test_client.post("/predict", json={"records": [{**RECORD, "alcohol": 13.0}]})
    assert response.json()["predictions"] == [
        {"premium": 0, "probability_premium": pytest.approx(0.9)}
    ]


# --- Entrada inválida -> 422 -------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="sin_records"),
        pytest.param({"records": []}, id="lista_vacia"),
        pytest.param({"records": [{k: v for k, v in RECORD.items() if k != "ph"}]}, id="falta_ph"),
        pytest.param({"records": [{**RECORD, "ph": 9.0}]}, id="ph_fuera_de_rango"),
        pytest.param({"records": [{**RECORD, "alcohol": "mucho"}]}, id="alcohol_no_numerico"),
        pytest.param({"records": [{**RECORD, "color": "red"}]}, id="campo_desconocido"),
        pytest.param(
            {"records": [RECORD] * (schemas.MAX_RECORDS + 1)}, id="demasiados_registros"
        ),
    ],
)
def test_predict_rechaza_entrada_invalida(client: TestClient, body: dict):
    response = client.post("/predict", json=body)
    assert response.status_code == 422


def test_el_error_422_dice_que_campo_falla(client: TestClient):
    response = client.post("/predict", json={"records": [{**RECORD, "ph": 9.0}]})
    assert response.json()["detail"][0]["loc"] == ["body", "records", 0, "ph"]


# --- Sin modelo -> 503 -------------------------------------------------------


def test_health_responde_200_sin_modelo(client_without_model: TestClient):
    assert client_without_model.get("/health").status_code == 200


def test_ready_responde_503_con_el_motivo(client_without_model: TestClient):
    response = client_without_model.get("/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert "ConnectionError" in body["reason"]
    assert "MLflow no responde" in body["reason"]


def test_model_info_y_predict_responden_503_sin_modelo(client_without_model: TestClient):
    assert client_without_model.get("/model-info").status_code == 503
    response = client_without_model.post("/predict", json={"records": [RECORD]})
    assert response.status_code == 503
    assert "MLflow no responde" in response.json()["detail"]


def test_la_carga_se_reintenta_hasta_que_mlflow_responde():
    attempts = {"n": 0}
    load = fake_loader()

    def flaky() -> LoadedModel:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise ConnectionError("MLflow no responde")
        return load()

    with TestClient(create_app(loader=flaky, retry_seconds=0.01)) as test_client:
        wait_until(test_client, lambda response: response.status_code == 200)
        assert test_client.get("/model-info").json()["model_version"] == "7"
    assert attempts["n"] == 3


# --- Contratos ---------------------------------------------------------------


def test_el_esquema_tiene_las_once_variables_con_los_rangos_del_etl():
    fields = schemas.WineRecord.model_fields
    assert list(fields) == config.FEATURES
    for name in config.FEATURES:
        low, high = RANGES[name]
        schemas.WineRecord(**{**RECORD, name: low})
        schemas.WineRecord(**{**RECORD, name: high})
        with pytest.raises(ValueError):
            schemas.WineRecord(**{**RECORD, name: high + 1})


def test_parse_model_uri():
    assert parse_model_uri("models:/wine@champion") == ("wine", "champion", None)
    assert parse_model_uri("models:/wine/3") == ("wine", None, "3")
    for uri in ["runs:/abc/model", "models:/wine", "models:/@champion", "models:/wine/latest"]:
        with pytest.raises(ModelLoadError):
            parse_model_uri(uri)
