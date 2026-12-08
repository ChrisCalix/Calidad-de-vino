"""Contratos del proyecto: única fuente de verdad para nombres y constantes.

Todo módulo (entrenamiento, API, drift, k8s) importa de aquí; nadie escribe
estos valores a mano en otro sitio.
"""

from __future__ import annotations

import os
from pathlib import Path

# --- Reproducibilidad -------------------------------------------------------
SEED = 42

# --- Rutas ------------------------------------------------------------------
ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
REPORTS_DIR = ROOT_DIR / "reports"

# --- Datos ------------------------------------------------------------------
# Las 11 propiedades fisicoquímicas del dataset Wine Quality (UCI), en el orden
# en que el modelo las espera.
FEATURES: list[str] = [
    "fixed_acidity",
    "volatile_acidity",
    "citric_acid",
    "residual_sugar",
    "chlorides",
    "free_sulfur_dioxide",
    "total_sulfur_dioxide",
    "density",
    "ph",
    "sulphates",
    "alcohol",
]
QUALITY_COLUMN = "quality"
TARGET = "premium"
# Un vino es "premium" si su nota de calidad es >= este umbral.
PREMIUM_THRESHOLD = 7
# Fracción de tintos que se aparta primero como lote de monitoreo sin drift.
MONITOR_SIZE = 0.15
# Fracción del resto que va a test.
TEST_SIZE = 0.2
CV_FOLDS = 5
# Umbral de probabilidad a partir del cual se predice premium.
DECISION_THRESHOLD = 0.5

# --- MLflow -----------------------------------------------------------------
# En el host el servidor se publica en 5678; dentro de la red de compose/k8s
# se sobreescribe con MLFLOW_TRACKING_URI (p. ej. http://mlflow:5000).
MLFLOW_TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5678")

# Experimento único de entrenamiento: todos los runs comparables viven aquí.
EXPERIMENT = "wine-premium"
# La prueba de humo escribe aparte para no mezclarse con los runs de entrenamiento.
EXPERIMENT_SMOKE = "wine-premium-dev"

MODEL_NAME = "wine-premium-classifier"
ALIAS_CHAMPION = "champion"
ALIAS_CHALLENGER = "challenger"

# Métrica con la que se comparan y promueven los modelos.
PRIMARY_METRIC = "test_f1_premium"

# URI que carga la API: siempre el alias, nunca un número de versión fijo.
MODEL_URI = os.getenv("MODEL_URI", f"models:/{MODEL_NAME}@{ALIAS_CHAMPION}")
