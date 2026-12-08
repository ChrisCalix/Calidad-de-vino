"""Esquema del dataset Wine Quality: nombres, tipos y rangos válidos.

Los rangos son límites físicos amplios, no los mínimos y máximos observados:
sirven para detectar datos corruptos (unidades equivocadas, columnas corridas),
no para recortar valores atípicos legítimos.
"""

from __future__ import annotations

import pandas as pd
from pandas.api import types as ptypes

from wine import config

# Cabeceras originales de UCI -> nombres del contrato en snake_case.
RAW_TO_SNAKE: dict[str, str] = {
    "fixed acidity": "fixed_acidity",
    "volatile acidity": "volatile_acidity",
    "citric acid": "citric_acid",
    "residual sugar": "residual_sugar",
    "chlorides": "chlorides",
    "free sulfur dioxide": "free_sulfur_dioxide",
    "total sulfur dioxide": "total_sulfur_dioxide",
    "density": "density",
    "pH": "ph",
    "sulphates": "sulphates",
    "alcohol": "alcohol",
    "quality": config.QUALITY_COLUMN,
}

COLUMNS: list[str] = [*config.FEATURES, config.QUALITY_COLUMN]

# (mínimo, máximo) inclusivos.
RANGES: dict[str, tuple[float, float]] = {
    "fixed_acidity": (2.0, 20.0),
    "volatile_acidity": (0.0, 2.5),
    "citric_acid": (0.0, 2.0),
    "residual_sugar": (0.0, 100.0),
    "chlorides": (0.0, 1.0),
    "free_sulfur_dioxide": (0.0, 400.0),
    "total_sulfur_dioxide": (0.0, 600.0),
    "density": (0.98, 1.05),
    "ph": (2.5, 4.5),
    "sulphates": (0.0, 2.5),
    "alcohol": (7.0, 16.0),
    config.QUALITY_COLUMN: (0.0, 10.0),
}


class DataValidationError(ValueError):
    """Los datos no cumplen el esquema; el mensaje dice qué y dónde."""


def rename_columns(raw: pd.DataFrame, name: str = "datos") -> pd.DataFrame:
    """Renombra las cabeceras de UCI a snake_case y las deja en el orden del contrato."""
    missing = sorted(set(RAW_TO_SNAKE) - set(raw.columns))
    extra = sorted(set(raw.columns) - set(RAW_TO_SNAKE))
    if missing or extra:
        raise DataValidationError(
            f"{name}: columnas inesperadas. Faltan: {missing}. Sobran: {extra}."
        )
    return raw.rename(columns=RAW_TO_SNAKE)[COLUMNS]


def validate(df: pd.DataFrame, name: str = "datos") -> None:
    """Falla con un error explícito si hay columnas, tipos, nulos o rangos inválidos."""
    if list(df.columns) != COLUMNS:
        raise DataValidationError(
            f"{name}: se esperaban las columnas {COLUMNS} y llegaron {list(df.columns)}."
        )
    if df.empty:
        raise DataValidationError(f"{name}: no hay filas.")

    not_numeric = [c for c in COLUMNS if not ptypes.is_numeric_dtype(df[c])]
    if not_numeric:
        tipos = {c: str(df[c].dtype) for c in not_numeric}
        raise DataValidationError(f"{name}: columnas no numéricas: {tipos}.")

    nulls = df.isna().sum()
    nulls = nulls[nulls > 0]
    if not nulls.empty:
        raise DataValidationError(f"{name}: valores nulos por columna: {nulls.to_dict()}.")

    quality = df[config.QUALITY_COLUMN]
    if not (quality == quality.round()).all():
        raise DataValidationError(f"{name}: '{config.QUALITY_COLUMN}' debe ser entera.")

    out_of_range: dict[str, dict[str, float | int]] = {}
    for column, (low, high) in RANGES.items():
        bad = df[(df[column] < low) | (df[column] > high)]
        if not bad.empty:
            out_of_range[column] = {
                "filas": len(bad),
                "min": float(bad[column].min()),
                "max": float(bad[column].max()),
                "rango_valido": f"[{low}, {high}]",
            }
    if out_of_range:
        raise DataValidationError(f"{name}: valores fuera de rango: {out_of_range}.")
