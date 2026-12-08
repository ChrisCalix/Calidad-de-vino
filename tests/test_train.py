"""Pruebas del entrenamiento con datos sintéticos: no necesitan MLflow ni la descarga."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from sklearn.pipeline import Pipeline

from wine import config
from wine.train import metrics, sweep, train

FAMILY_PARAMS = {
    "logistic_regression": {"C": 1.0},
    "random_forest": {"n_estimators": 20, "max_depth": 4},
    "hist_gradient_boosting": {"max_iter": 20, "max_depth": 3},
}


def make_split(n: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame(rng.normal(size=(n, len(config.FEATURES))), columns=config.FEATURES)
    signal = frame["alcohol"] + 0.5 * frame["sulphates"] + rng.normal(scale=0.5, size=n)
    frame[config.QUALITY_COLUMN] = 5
    frame[config.TARGET] = (signal > 1.0).astype(int)
    return frame


@pytest.fixture(scope="module")
def data() -> tuple[pd.DataFrame, pd.DataFrame]:
    return make_split(300, seed=1), make_split(120, seed=2)


@pytest.mark.parametrize("family", sorted(train.FAMILIES))
def test_cada_familia_entrena_y_reporta_todas_las_metricas(family, data):
    evaluation = train.fit_and_evaluate(family, FAMILY_PARAMS[family], *data)
    assert isinstance(evaluation.pipeline, Pipeline)
    logged = evaluation.as_mlflow_metrics()
    assert config.PRIMARY_METRIC in logged
    for name in metrics.CV_SCORING:
        assert f"test_{name}" in logged
        assert f"cv_{name}_mean" in logged
        assert f"cv_{name}_std" in logged
    assert all(0.0 <= value <= 1.0 for value in logged.values())


@pytest.mark.parametrize("family", sorted(train.FAMILIES))
def test_misma_configuracion_da_metricas_identicas(family, data):
    first = train.fit_and_evaluate(family, FAMILY_PARAMS[family], *data)
    second = train.fit_and_evaluate(family, FAMILY_PARAMS[family], *data)
    assert first.as_mlflow_metrics() == second.as_mlflow_metrics()
    np.testing.assert_array_equal(first.test_proba, second.test_proba)


def test_el_modelo_solo_usa_las_11_variables(data):
    evaluation = train.fit_and_evaluate("logistic_regression", {"C": 1.0}, *data)
    assert list(evaluation.pipeline.feature_names_in_) == config.FEATURES


def test_familia_desconocida_falla():
    with pytest.raises(ValueError, match="Familia desconocida"):
        train.build_pipeline("xgboost", {})


def test_logistica_es_balanceada():
    classifier = train.build_pipeline("logistic_regression", {"C": 1.0})[-1]
    assert classifier.class_weight == "balanced"


def test_compute_metrics_caso_conocido():
    y_true = [0, 0, 1, 1]
    y_proba = [0.1, 0.6, 0.4, 0.9]
    result = metrics.compute_metrics(y_true, y_proba, threshold=0.5)
    assert result["precision_premium"] == 0.5
    assert result["recall_premium"] == 0.5
    assert result["f1_premium"] == 0.5
    assert result["balanced_accuracy"] == 0.5
    assert result["roc_auc"] == 0.75


def test_baseline_stats_cubre_las_11_variables(data):
    stats = train.baseline_stats(data[0])
    assert stats["n_rows"] == 300
    assert list(stats["features"]) == config.FEATURES
    assert {"mean", "std", "min", "max", "50%"} <= set(stats["features"]["alcohol"])


def test_parse_params_tipa_los_valores():
    parsed = train.parse_params(["n_estimators=200", "max_depth=null", "C=0.1", "w=balanced"])
    assert parsed == {"n_estimators": 200, "max_depth": None, "C": 0.1, "w": "balanced"}


def test_sweep_tiene_3_variantes_y_al_menos_8_runs():
    entries = sweep.load_sweep()
    assert len(entries) >= 8
    by_family: dict[str, list[dict]] = {}
    for entry in entries:
        by_family.setdefault(entry["family"], []).append(entry["params"])
    assert set(by_family) == set(train.FAMILIES)
    for family, combos in by_family.items():
        assert len(combos) >= 2, family
        assert len({str(sorted(combo.items())) for combo in combos}) == len(combos)
