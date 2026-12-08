"""Esquemas de entrada y salida de la API.

Los rangos de cada variable son los mismos que valida el ETL
(`wine.data.schema.RANGES`): límites físicos amplios que detectan datos corruptos,
no recortes de valores atípicos legítimos.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from wine.data.schema import RANGES

# Máximo de registros por petición: acota memoria y tiempo de respuesta.
MAX_RECORDS = 1000


def _feature(name: str) -> Any:
    low, high = RANGES[name]
    return Field(ge=low, le=high, allow_inf_nan=False)


class WineRecord(BaseModel):
    """Las 11 propiedades fisicoquímicas de un vino, en el orden del contrato."""

    model_config = ConfigDict(extra="forbid")

    fixed_acidity: float = _feature("fixed_acidity")
    volatile_acidity: float = _feature("volatile_acidity")
    citric_acid: float = _feature("citric_acid")
    residual_sugar: float = _feature("residual_sugar")
    chlorides: float = _feature("chlorides")
    free_sulfur_dioxide: float = _feature("free_sulfur_dioxide")
    total_sulfur_dioxide: float = _feature("total_sulfur_dioxide")
    density: float = _feature("density")
    ph: float = _feature("ph")
    sulphates: float = _feature("sulphates")
    alcohol: float = _feature("alcohol")


class PredictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    records: list[WineRecord] = Field(min_length=1, max_length=MAX_RECORDS)


class Prediction(BaseModel):
    premium: int = Field(ge=0, le=1)
    probability_premium: float = Field(ge=0.0, le=1.0)


class PredictResponse(BaseModel):
    predictions: list[Prediction]
    model_version: str
    model_alias: str | None
    run_id: str
    served_by: str


class ModelInfo(BaseModel):
    model_name: str
    model_version: str
    model_alias: str | None
    run_id: str
    loaded_at: datetime
    served_by: str
