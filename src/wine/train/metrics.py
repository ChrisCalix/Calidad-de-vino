"""Métricas y figuras de evaluación para el clasificador premium.

Todas las métricas de clase se refieren a la clase positiva (premium = 1), que
es la minoritaria.
"""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")  # sin pantalla: las figuras solo se guardan

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.figure import Figure
from numpy.typing import ArrayLike
from sklearn.metrics import (
    ConfusionMatrixDisplay,
    PrecisionRecallDisplay,
    RocCurveDisplay,
    average_precision_score,
    balanced_accuracy_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)

# nombre de la métrica -> scorer de scikit-learn para la validación cruzada
CV_SCORING: dict[str, str] = {
    "f1_premium": "f1",
    "precision_premium": "precision",
    "recall_premium": "recall",
    "roc_auc": "roc_auc",
    "pr_auc": "average_precision",
    "balanced_accuracy": "balanced_accuracy",
}

LABELS = ["no premium", "premium"]


def predict_labels(y_proba: ArrayLike, threshold: float) -> np.ndarray:
    return (np.asarray(y_proba) >= threshold).astype(int)


def compute_metrics(y_true: ArrayLike, y_proba: ArrayLike, threshold: float) -> dict[str, float]:
    """Métricas sobre probabilidades de la clase premium con un umbral de decisión."""
    y_pred = predict_labels(y_proba, threshold)
    return {
        "f1_premium": float(f1_score(y_true, y_pred, zero_division=0)),
        "precision_premium": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall_premium": float(recall_score(y_true, y_pred, zero_division=0)),
        "roc_auc": float(roc_auc_score(y_true, y_proba)),
        "pr_auc": float(average_precision_score(y_true, y_proba)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
    }


def confusion_figure(y_true: ArrayLike, y_proba: ArrayLike, threshold: float) -> Figure:
    fig, ax = plt.subplots(figsize=(4.5, 4))
    ConfusionMatrixDisplay.from_predictions(
        y_true,
        predict_labels(y_proba, threshold),
        display_labels=LABELS,
        cmap="Blues",
        colorbar=False,
        ax=ax,
    )
    ax.set_title(f"Matriz de confusión en test (umbral {threshold})")
    fig.tight_layout()
    return fig


def roc_figure(y_true: ArrayLike, y_proba: ArrayLike) -> Figure:
    fig, ax = plt.subplots(figsize=(4.5, 4))
    RocCurveDisplay.from_predictions(y_true, y_proba, name="premium", ax=ax)
    ax.plot([0, 1], [0, 1], linestyle="--", color="grey", linewidth=1)
    ax.set_title("Curva ROC en test")
    fig.tight_layout()
    return fig


def pr_figure(y_true: ArrayLike, y_proba: ArrayLike) -> Figure:
    fig, ax = plt.subplots(figsize=(4.5, 4))
    PrecisionRecallDisplay.from_predictions(y_true, y_proba, name="premium", ax=ax)
    ax.set_title("Curva precisión-recall en test")
    fig.tight_layout()
    return fig
