"""Ejecuta todos los runs de experiments/sweep.yaml y muestra la tabla comparativa.

Uso:
    PYTHONPATH=src MLFLOW_TRACKING_URI=http://localhost:5678 python -m wine.train.sweep
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import mlflow
import pandas as pd
import yaml

from wine import config
from wine.train import train

SWEEP_FILE = config.ROOT_DIR / "experiments" / "sweep.yaml"
TABLE_METRICS = [
    config.PRIMARY_METRIC,
    "test_precision_premium",
    "test_recall_premium",
    "test_roc_auc",
    "test_pr_auc",
    "cv_f1_premium_mean",
]


def load_sweep(path: Path = SWEEP_FILE) -> list[dict[str, Any]]:
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    runs = spec["runs"]
    for entry in runs:
        if entry["family"] not in train.FAMILIES:
            raise ValueError(f"Familia desconocida en {path.name}: {entry['family']}")
        entry.setdefault("params", {})
    return runs


def runs_table() -> pd.DataFrame:
    """Runs del experimento ordenados de mayor a menor por la métrica principal."""
    mlflow.set_tracking_uri(config.MLFLOW_TRACKING_URI)
    runs = mlflow.search_runs(
        experiment_names=[config.EXPERIMENT],
        order_by=[f"metrics.{config.PRIMARY_METRIC} DESC"],
    )
    if runs.empty:
        return runs
    table = pd.DataFrame(
        {
            "run_id": runs["run_id"].str[:8],
            "run": runs["tags.mlflow.runName"],
            "variante": runs["tags.variant"],
        }
    )
    for metric in TABLE_METRICS:
        table[metric.removeprefix("test_")] = runs[f"metrics.{metric}"].round(4)
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--table-only", action="store_true", help="solo muestra la tabla")
    args = parser.parse_args(argv)

    if not args.table_only:
        entries = load_sweep()
        for number, entry in enumerate(entries, start=1):
            run_id = train.log_run(entry["family"], entry["params"])
            name = train.run_name_for(entry["family"], entry["params"])
            print(f"[{number}/{len(entries)}] {name} -> run {run_id}")

    table = runs_table()
    print(f"\nRuns en '{config.EXPERIMENT}' por {config.PRIMARY_METRIC} (desc): {len(table)}")
    print(table.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
