"""ETL: de los CSV crudos de UCI a los conjuntos listos para entrenar y monitorear.

Uso:
    PYTHONPATH=src python -m wine.data.etl

Pasos, en este orden: renombrar a snake_case, validar el esquema, eliminar
duplicados, crear `premium` y solo entonces dividir. Deduplicar antes de dividir
evita que la misma fila caiga en train y en test.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd

from wine import config
from wine.data import download, schema, split

STATS_FILE = "etl_stats.json"
OUTPUT_COLUMNS: list[str] = [*config.FEATURES, config.QUALITY_COLUMN, config.TARGET]


@dataclass(frozen=True)
class CleanStats:
    filas_crudas: int
    duplicados_eliminados: int
    filas_limpias: int
    premium: int
    tasa_premium: float


def load_raw(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"No existe {path}. Ejecuta primero `make data`.")
    return pd.read_csv(path, sep=";")


def clean(raw: pd.DataFrame, name: str = "datos") -> tuple[pd.DataFrame, CleanStats]:
    """Renombra, valida, deduplica y crea la columna objetivo."""
    df = schema.rename_columns(raw, name)
    schema.validate(df, name)

    # Dos filas con las mismas 11 variables son el mismo vino para el modelo,
    # así que se deduplica por variables y se conserva la primera aparición.
    deduped = df.drop_duplicates(subset=config.FEATURES, keep="first").reset_index(drop=True)
    deduped[config.QUALITY_COLUMN] = deduped[config.QUALITY_COLUMN].astype("int64")
    deduped[config.TARGET] = (
        deduped[config.QUALITY_COLUMN] >= config.PREMIUM_THRESHOLD
    ).astype("int64")
    deduped = deduped[OUTPUT_COLUMNS]

    premium = int(deduped[config.TARGET].sum())
    stats = CleanStats(
        filas_crudas=len(df),
        duplicados_eliminados=len(df) - len(deduped),
        filas_limpias=len(deduped),
        premium=premium,
        tasa_premium=round(premium / len(deduped), 4),
    )
    return deduped, stats


def _describe(df: pd.DataFrame) -> dict[str, float | int]:
    premium = int(df[config.TARGET].sum())
    return {"filas": len(df), "premium": premium, "tasa_premium": round(premium / len(df), 4)}


def run(raw_dir: Path = config.RAW_DIR, out_dir: Path = config.PROCESSED_DIR) -> dict:
    """Ejecuta el ETL completo y escribe los cuatro CSV y las estadísticas."""
    red, red_stats = clean(load_raw(raw_dir / download.FILES["red"]), "tintos")
    white, white_stats = clean(load_raw(raw_dir / download.FILES["white"]), "blancos")
    splits = split.split_red(red)

    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        split.TRAIN_FILE: splits.train,
        split.TEST_FILE: splits.test,
        split.MONITOR_GREEN_FILE: splits.monitor_green,
        split.MONITOR_RED_WHITE_FILE: white,
    }
    for filename, frame in outputs.items():
        frame.to_csv(out_dir / filename, index=False)

    stats = {
        "seed": config.SEED,
        "umbral_premium": config.PREMIUM_THRESHOLD,
        "tintos": asdict(red_stats),
        "blancos": asdict(white_stats),
        "conjuntos": {name: _describe(frame) for name, frame in outputs.items()},
        "solapamiento": {
            "train_test": split.overlap(splits.train, splits.test),
            "train_monitor_green": split.overlap(splits.train, splits.monitor_green),
            "test_monitor_green": split.overlap(splits.test, splits.monitor_green),
        },
    }
    (out_dir / STATS_FILE).write_text(
        json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return stats


def main() -> int:
    stats = run()
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
