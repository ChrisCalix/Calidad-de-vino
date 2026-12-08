"""Registra versiones en el Model Registry y mueve los aliases champion y challenger.

Uso (con PYTHONPATH=src y MLFLOW_TRACKING_URI=http://localhost:5678):
    python -m wine.train.register register   # una versión por variante + aliases
    python -m wine.train.register list       # versiones con alias, run y métrica
    python -m wine.train.register promote    # challenger pasa a ser champion
    python -m wine.train.register check      # carga MODEL_URI y predice una fila

`register` toma el mejor run de cada variante según test_f1_premium. Es
idempotente: si un run ya tiene versión, no crea otra.
"""

from __future__ import annotations

import argparse

import mlflow
import pandas as pd
from mlflow import MlflowClient
from mlflow.entities import Run
from mlflow.entities.model_registry import ModelVersion

from wine import config
from wine.data import split
from wine.train import train

MODEL_DESCRIPTION = (
    "Clasificador binario de vino premium (quality >= 7) entrenado solo con tintos de "
    "Wine Quality (UCI id 186). Una versión por variante; la API carga el alias champion."
)
TAG_VARIANT = "variant"
TAG_THRESHOLD = "decision_threshold"
TAG_METRIC = config.PRIMARY_METRIC
TAG_SOURCE_RUN = "source_run_id"


def _client() -> MlflowClient:
    mlflow.set_tracking_uri(config.MLFLOW_TRACKING_URI)
    return MlflowClient()


def best_run_per_variant(client: MlflowClient) -> dict[str, Run]:
    """El run terminado con mayor métrica principal de cada variante."""
    experiment = client.get_experiment_by_name(config.EXPERIMENT)
    if experiment is None:
        raise RuntimeError(f"No existe el experimento '{config.EXPERIMENT}': ejecuta el sweep.")
    runs = client.search_runs(
        [experiment.experiment_id],
        filter_string="attributes.status = 'FINISHED'",
        order_by=[f"metrics.{config.PRIMARY_METRIC} DESC", "attributes.start_time ASC"],
    )
    best: dict[str, Run] = {}
    for run in runs:
        variant = run.data.tags.get(TAG_VARIANT)
        if variant in train.FAMILIES and variant not in best:
            best[variant] = run
    missing = sorted(set(train.FAMILIES) - set(best))
    if missing:
        raise RuntimeError(f"Faltan runs de estas variantes: {missing}.")
    return {variant: best[variant] for variant in train.FAMILIES}


def versions(client: MlflowClient) -> list[ModelVersion]:
    """Versiones del modelo, de la más antigua a la más nueva, con sus aliases."""
    found = client.search_model_versions(f"name = '{config.MODEL_NAME}'")
    # search_model_versions no devuelve aliases; get_model_version sí.
    full = [client.get_model_version(config.MODEL_NAME, version.version) for version in found]
    return sorted(full, key=lambda version: int(version.version))


def _metric(version: ModelVersion) -> float:
    return float(version.tags[TAG_METRIC])


def register(client: MlflowClient) -> list[ModelVersion]:
    """Crea una versión por variante y asigna champion y challenger."""
    if not client.search_registered_models(f"name = '{config.MODEL_NAME}'"):
        client.create_registered_model(config.MODEL_NAME, description=MODEL_DESCRIPTION)

    by_run = {version.tags.get(TAG_SOURCE_RUN): version for version in versions(client)}
    for variant, run in best_run_per_variant(client).items():
        run_id = run.info.run_id
        if run_id in by_run:
            print(f"{variant}: el run {run_id[:8]} ya es la versión {by_run[run_id].version}")
            continue
        metric = run.data.metrics[config.PRIMARY_METRIC]
        version = mlflow.register_model(
            f"runs:/{run_id}/{train.MODEL_ARTIFACT}",
            config.MODEL_NAME,
            tags={
                TAG_VARIANT: variant,
                TAG_THRESHOLD: run.data.params["decision_threshold"],
                TAG_METRIC: f"{metric:.6f}",
                TAG_SOURCE_RUN: run_id,
            },
        )
        client.update_model_version(
            config.MODEL_NAME,
            version.version,
            description=(
                f"Mejor run de la variante {variant} ({run.info.run_name}). "
                f"{config.PRIMARY_METRIC} = {metric:.4f}. Run de origen: {run_id}."
            ),
        )
        print(f"{variant}: run {run_id[:8]} registrado como versión {version.version}")

    ranked = sorted(versions(client), key=_metric, reverse=True)
    if len(ranked) < 2:
        raise RuntimeError("Hacen falta al menos dos versiones para champion y challenger.")
    client.set_registered_model_alias(config.MODEL_NAME, config.ALIAS_CHAMPION, ranked[0].version)
    client.set_registered_model_alias(
        config.MODEL_NAME, config.ALIAS_CHALLENGER, ranked[1].version
    )
    return versions(client)


def promote(client: MlflowClient) -> tuple[str, str]:
    """Challenger pasa a champion y el champion anterior queda como challenger."""
    champion = client.get_model_version_by_alias(config.MODEL_NAME, config.ALIAS_CHAMPION)
    challenger = client.get_model_version_by_alias(config.MODEL_NAME, config.ALIAS_CHALLENGER)
    client.set_registered_model_alias(config.MODEL_NAME, config.ALIAS_CHAMPION, challenger.version)
    client.set_registered_model_alias(config.MODEL_NAME, config.ALIAS_CHALLENGER, champion.version)
    return champion.version, challenger.version


def versions_table(client: MlflowClient) -> pd.DataFrame:
    rows = [
        {
            "version": version.version,
            "alias": ",".join(sorted(version.aliases)) or "-",
            "variante": version.tags.get(TAG_VARIANT, "?"),
            config.PRIMARY_METRIC: round(_metric(version), 4),
            TAG_THRESHOLD: version.tags.get(TAG_THRESHOLD, "?"),
            "run_id": version.run_id,
        }
        for version in versions(client)
    ]
    return pd.DataFrame(rows)


def check() -> None:
    """Carga el modelo como lo hará la API (MODEL_URI) y predice la primera fila de test."""
    mlflow.set_tracking_uri(config.MLFLOW_TRACKING_URI)
    model = mlflow.pyfunc.load_model(config.MODEL_URI)
    row = train.load_split(split.TEST_FILE).head(1)
    features, target = train.features_and_target(row)
    prediction = model.predict(features)
    print(f"MODEL_URI   : {config.MODEL_URI}")
    print(f"run de origen: {model.metadata.run_id}")
    print(f"entrada     : {features.iloc[0].to_dict()}")
    print(f"predicción  : {int(prediction[0])} (premium real: {int(target.iloc[0])})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["register", "list", "promote", "check"])
    args = parser.parse_args(argv)
    client = _client()

    if args.command == "check":
        check()
        return 0
    if args.command == "register":
        register(client)
    elif args.command == "promote":
        old, new = promote(client)
        print(f"champion: versión {old} -> versión {new}; challenger: versión {old}")
    print(f"\nVersiones de '{config.MODEL_NAME}':")
    print(versions_table(client).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
