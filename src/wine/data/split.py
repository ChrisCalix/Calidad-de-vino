"""Particiones reproducibles de los tintos ya deduplicados.

De los tintos salen tres conjuntos disjuntos, todos estratificados por `premium`
y con SEED fija:

- monitor_green: lote del mismo origen que el entrenamiento, para comprobar en la
  etapa 6 que el detector de drift NO se dispara cuando no debe.
- test: evaluación final de los modelos.
- train: entrenamiento y validación cruzada.

Los blancos no pasan por aquí: completos forman monitor_red_white, el lote con
drift real.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
from sklearn.model_selection import train_test_split

from wine import config

TRAIN_FILE = "train.csv"
TEST_FILE = "test.csv"
MONITOR_GREEN_FILE = "monitor_green.csv"
MONITOR_RED_WHITE_FILE = "monitor_red_white.csv"


@dataclass(frozen=True)
class RedSplits:
    train: pd.DataFrame
    test: pd.DataFrame
    monitor_green: pd.DataFrame


def split_red(red: pd.DataFrame) -> RedSplits:
    """Divide los tintos deduplicados en train, test y monitor_green."""
    if red.duplicated(subset=config.FEATURES).any():
        raise ValueError("split_red recibió duplicados: deduplica antes de dividir.")

    rest, monitor_green = train_test_split(
        red,
        test_size=config.MONITOR_SIZE,
        stratify=red[config.TARGET],
        random_state=config.SEED,
    )
    train, test = train_test_split(
        rest,
        test_size=config.TEST_SIZE,
        stratify=rest[config.TARGET],
        random_state=config.SEED,
    )
    splits = RedSplits(
        train=train.reset_index(drop=True),
        test=test.reset_index(drop=True),
        monitor_green=monitor_green.reset_index(drop=True),
    )
    assert_disjoint(splits.train, splits.test, "train", "test")
    assert_disjoint(splits.train, splits.monitor_green, "train", "monitor_green")
    assert_disjoint(splits.test, splits.monitor_green, "test", "monitor_green")
    return splits


def overlap(a: pd.DataFrame, b: pd.DataFrame) -> int:
    """Número de filas de `a` cuyas 11 variables aparecen también en `b`."""
    return len(a.merge(b[config.FEATURES].drop_duplicates(), on=config.FEATURES, how="inner"))


def assert_disjoint(a: pd.DataFrame, b: pd.DataFrame, name_a: str, name_b: str) -> None:
    shared = overlap(a, b)
    if shared:
        raise ValueError(f"Fuga de datos: {shared} filas de {name_a} están también en {name_b}.")
