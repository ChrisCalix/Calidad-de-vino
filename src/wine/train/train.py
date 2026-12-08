"""Entrena una variante del clasificador premium y la registra como run en MLflow.

Uso:
    PYTHONPATH=src MLFLOW_TRACKING_URI=http://localhost:5678 \\
        python -m wine.train.train --family random_forest --param n_estimators=200

    # Solo calcular métricas, sin escribir en MLflow:
    PYTHONPATH=src python -m wine.train.train --family random_forest --no-log

Cada run usa los mismos train.csv y test.csv y la misma semilla, así que las
diferencias entre runs se deben solo a la familia y a los hiperparámetros.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import mlflow
import numpy as np
import pandas as pd
import yaml
from mlflow.models import infer_signature
from sklearn.base import BaseEstimator
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_validate
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from wine import config
from wine.data import split
from wine.train import metrics

Params = dict[str, Any]

MODEL_ARTIFACT = "model"
BASELINE_STATS_FILE = "baseline_stats.json"
# Paquetes que necesita quien cargue el modelo, con las versiones de este entorno.
MODEL_PACKAGES = ["mlflow", "scikit-learn", "pandas", "numpy", "skops"]


def _logistic_regression(params: Params) -> list[tuple[str, BaseEstimator]]:
    classifier = LogisticRegression(
        class_weight="balanced", max_iter=1000, random_state=config.SEED, **params
    )
    return [("scaler", StandardScaler()), ("classifier", classifier)]


def _random_forest(params: Params) -> list[tuple[str, BaseEstimator]]:
    return [("classifier", RandomForestClassifier(random_state=config.SEED, **params))]


def _hist_gradient_boosting(params: Params) -> list[tuple[str, BaseEstimator]]:
    return [("classifier", HistGradientBoostingClassifier(random_state=config.SEED, **params))]


FAMILIES: dict[str, Callable[[Params], list[tuple[str, BaseEstimator]]]] = {
    "logistic_regression": _logistic_regression,
    "random_forest": _random_forest,
    "hist_gradient_boosting": _hist_gradient_boosting,
}


# El modelo se guarda en formato skops, que no ejecuta código al cargar (a
# diferencia de pickle) y solo reconstruye tipos declarados como confiables.
# Estos son los tipos internos de scikit-learn que cada familia necesita; los
# archivos los genera este mismo script, así que su origen es conocido.
SKOPS_TRUSTED_TYPES: dict[str, list[str]] = {
    "logistic_regression": [],
    "random_forest": ["sklearn.tree._tree.Tree"],
    "hist_gradient_boosting": [
        "sklearn.ensemble._hist_gradient_boosting.predictor.TreePredictor"
    ],
}


@dataclass(frozen=True)
class Evaluation:
    pipeline: Pipeline
    cv_metrics: dict[str, float]
    test_metrics: dict[str, float]
    test_proba: np.ndarray

    def as_mlflow_metrics(self) -> dict[str, float]:
        return {**self.cv_metrics, **self.test_metrics}


def build_pipeline(family: str, params: Params) -> Pipeline:
    if family not in FAMILIES:
        raise ValueError(f"Familia desconocida '{family}'. Opciones: {sorted(FAMILIES)}.")
    return Pipeline(FAMILIES[family](params))


def load_split(filename: str) -> pd.DataFrame:
    path = config.PROCESSED_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"No existe {path}. Ejecuta `make data` y `make etl`.")
    return pd.read_csv(path)


def features_and_target(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    return df[config.FEATURES].astype("float64"), df[config.TARGET].astype("int64")


def fit_and_evaluate(
    family: str, params: Params, train: pd.DataFrame, test: pd.DataFrame
) -> Evaluation:
    """CV estratificada sobre train, ajuste final con todo train y evaluación en test."""
    x_train, y_train = features_and_target(train)
    x_test, y_test = features_and_target(test)

    folds = StratifiedKFold(n_splits=config.CV_FOLDS, shuffle=True, random_state=config.SEED)
    scores = cross_validate(
        build_pipeline(family, params), x_train, y_train, cv=folds, scoring=metrics.CV_SCORING
    )
    cv_metrics: dict[str, float] = {}
    for name in metrics.CV_SCORING:
        cv_metrics[f"cv_{name}_mean"] = float(np.mean(scores[f"test_{name}"]))
        cv_metrics[f"cv_{name}_std"] = float(np.std(scores[f"test_{name}"]))

    pipeline = build_pipeline(family, params).fit(x_train, y_train)
    test_proba = pipeline.predict_proba(x_test)[:, 1]
    test_metrics = {
        f"test_{name}": value
        for name, value in metrics.compute_metrics(
            y_test, test_proba, config.DECISION_THRESHOLD
        ).items()
    }
    return Evaluation(pipeline, cv_metrics, test_metrics, test_proba)


def baseline_stats(train: pd.DataFrame) -> dict[str, Any]:
    """Estadísticas del train que la etapa de drift usará como referencia."""
    described = train[config.FEATURES].describe(percentiles=[0.05, 0.25, 0.5, 0.75, 0.95])
    return {
        "n_rows": len(train),
        "premium_rate": float(train[config.TARGET].mean()),
        "features": {
            feature: {stat: float(value) for stat, value in described[feature].items()}
            for feature in config.FEATURES
        },
    }


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=config.ROOT_DIR, capture_output=True, text=True, check=False
    )
    return result.stdout.strip()


def git_tags() -> dict[str, str]:
    """Commit del código que entrena y si había cambios sin commitear."""
    return {
        "git_commit": _git("rev-parse", "HEAD") or "desconocido",
        "git_dirty": str(bool(_git("status", "--porcelain"))).lower(),
        "owner": _git("config", "user.name") or "desconocido",
    }


def run_name_for(family: str, params: Params) -> str:
    suffix = "-".join(f"{key}={value}" for key, value in sorted(params.items()))
    return f"{family}-{suffix}" if suffix else family


def log_run(family: str, params: Params, run_name: str | None = None) -> str:
    """Entrena, evalúa y registra todo en un run de MLflow. Devuelve el run_id."""
    train = load_split(split.TRAIN_FILE)
    test = load_split(split.TEST_FILE)
    evaluation = fit_and_evaluate(family, params, train, test)
    x_train, _ = features_and_target(train)
    _, y_test = features_and_target(test)

    mlflow.set_tracking_uri(config.MLFLOW_TRACKING_URI)
    mlflow.set_experiment(config.EXPERIMENT)
    with mlflow.start_run(run_name=run_name or run_name_for(family, params)) as run:
        mlflow.set_tags({**git_tags(), "variant": family})
        mlflow.log_params(
            {
                "model_type": family,
                **params,
                "seed": config.SEED,
                "cv_folds": config.CV_FOLDS,
                "decision_threshold": config.DECISION_THRESHOLD,
            }
        )
        mlflow.log_metrics(evaluation.as_mlflow_metrics())

        for frame, filename, context in (
            (train, split.TRAIN_FILE, "training"),
            (test, split.TEST_FILE, "testing"),
        ):
            dataset = mlflow.data.from_pandas(
                frame,
                source=str(Path("data/processed") / filename),
                targets=config.TARGET,
                name=f"wine-red-{Path(filename).stem}",
            )
            mlflow.log_input(dataset, context=context)

        figures = {
            "confusion_matrix.png": metrics.confusion_figure(
                y_test, evaluation.test_proba, config.DECISION_THRESHOLD
            ),
            "roc_curve.png": metrics.roc_figure(y_test, evaluation.test_proba),
            "pr_curve.png": metrics.pr_figure(y_test, evaluation.test_proba),
        }
        for filename, figure in figures.items():
            mlflow.log_figure(figure, f"figures/{filename}")
            plt.close(figure)

        mlflow.log_dict(baseline_stats(train), BASELINE_STATS_FILE)

        example = x_train.head(3)
        mlflow.sklearn.log_model(
            evaluation.pipeline,
            name=MODEL_ARTIFACT,
            serialization_format="skops",
            skops_trusted_types=SKOPS_TRUSTED_TYPES[family],
            signature=infer_signature(example, evaluation.pipeline.predict(example)),
            input_example=example,
            pip_requirements=[f"{package}=={version(package)}" for package in MODEL_PACKAGES],
        )
        return run.info.run_id


def parse_params(pairs: list[str]) -> Params:
    """Convierte ['n_estimators=200', 'max_depth=null'] en un dict tipado."""
    params: Params = {}
    for pair in pairs:
        key, _, raw = pair.partition("=")
        if not key or not raw:
            raise ValueError(f"Parámetro inválido '{pair}': usa clave=valor.")
        params[key] = yaml.safe_load(raw)
    return params


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--family", required=True, choices=sorted(FAMILIES))
    parser.add_argument("--param", action="append", default=[], metavar="CLAVE=VALOR")
    parser.add_argument("--no-log", action="store_true", help="no escribe en MLflow")
    args = parser.parse_args(argv)
    params = parse_params(args.param)

    if args.no_log:
        evaluation = fit_and_evaluate(
            args.family, params, load_split(split.TRAIN_FILE), load_split(split.TEST_FILE)
        )
        print(json.dumps(evaluation.as_mlflow_metrics(), indent=2, sort_keys=True))
    else:
        print(f"run_id: {log_run(args.family, params)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
