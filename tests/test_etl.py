"""Pruebas del ETL: esquema, rangos, duplicados y ausencia de fuga entre splits.

Usan datos sintéticos con el formato crudo de UCI, así que no dependen de la
descarga. La última prueba revisa los CSV reales si ya se generaron.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from wine import config
from wine.data import etl, schema, split

SNAKE_TO_RAW = {snake: raw for raw, snake in schema.RAW_TO_SNAKE.items()}


def make_raw(n: int = 400, seed: int = 0) -> pd.DataFrame:
    """Filas válidas y sin duplicados, con las cabeceras originales de UCI."""
    rng = np.random.default_rng(seed)
    data = {}
    for column in config.FEATURES:
        low, high = schema.RANGES[column]
        data[SNAKE_TO_RAW[column]] = rng.uniform(low, high, n).round(4)
    data["quality"] = rng.integers(3, 9, n)
    return pd.DataFrame(data)


def test_clean_renombra_a_snake_case_y_ordena_columnas():
    cleaned, _ = etl.clean(make_raw())
    assert list(cleaned.columns) == [*config.FEATURES, "quality", "premium"]
    assert "ph" in cleaned.columns and "pH" not in cleaned.columns


def test_clean_crea_premium_con_umbral_7():
    cleaned, stats = etl.clean(make_raw())
    assert set(cleaned["premium"].unique()) <= {0, 1}
    assert ((cleaned["quality"] >= 7) == (cleaned["premium"] == 1)).all()
    assert stats.premium == int(cleaned["premium"].sum())


def test_columna_faltante_falla_con_mensaje():
    raw = make_raw().drop(columns=["alcohol"])
    with pytest.raises(schema.DataValidationError, match="alcohol"):
        etl.clean(raw, "prueba")


def test_columna_sobrante_falla():
    raw = make_raw().assign(wine_type="red")
    with pytest.raises(schema.DataValidationError, match="wine_type"):
        etl.clean(raw)


def test_nulos_fallan():
    raw = make_raw()
    raw.loc[3, "pH"] = np.nan
    with pytest.raises(schema.DataValidationError, match="nulos"):
        etl.clean(raw)


def test_tipo_no_numerico_falla():
    raw = make_raw().astype({"density": "object"})
    raw.loc[0, "density"] = "n/a"
    with pytest.raises(schema.DataValidationError, match="no numéricas"):
        etl.clean(raw)


@pytest.mark.parametrize(
    ("column", "value"),
    [("pH", 14.0), ("alcohol", 95.0), ("chlorides", -0.1), ("quality", 11)],
)
def test_fuera_de_rango_falla(column: str, value: float):
    raw = make_raw()
    raw.loc[0, column] = value
    with pytest.raises(schema.DataValidationError, match="fuera de rango"):
        etl.clean(raw)


def test_quality_no_entera_falla():
    raw = make_raw().astype({"quality": "float64"})
    raw.loc[0, "quality"] = 5.5
    with pytest.raises(schema.DataValidationError, match="entera"):
        etl.clean(raw)


def test_clean_elimina_duplicados():
    raw = make_raw(100)
    duplicated = pd.concat([raw, raw.iloc[:25]], ignore_index=True)
    cleaned, stats = etl.clean(duplicated)
    assert stats.filas_crudas == 125
    assert stats.duplicados_eliminados == 25
    assert len(cleaned) == 100
    assert not cleaned.duplicated(subset=config.FEATURES).any()


def test_split_rechaza_datos_sin_deduplicar():
    cleaned, _ = etl.clean(make_raw(100))
    with pytest.raises(ValueError, match="deduplica"):
        split.split_red(pd.concat([cleaned, cleaned.iloc[:5]], ignore_index=True))


def test_split_sin_fuga_y_completo():
    cleaned, _ = etl.clean(make_raw())
    splits = split.split_red(cleaned)
    assert split.overlap(splits.train, splits.test) == 0
    assert split.overlap(splits.train, splits.monitor_green) == 0
    assert split.overlap(splits.test, splits.monitor_green) == 0
    assert len(splits.train) + len(splits.test) + len(splits.monitor_green) == len(cleaned)


def test_split_estratificado_y_reproducible():
    cleaned, _ = etl.clean(make_raw())
    first = split.split_red(cleaned)
    second = split.split_red(cleaned)
    pd.testing.assert_frame_equal(first.train, second.train)
    pd.testing.assert_frame_equal(first.test, second.test)
    rate = cleaned["premium"].mean()
    for part in (first.train, first.test, first.monitor_green):
        assert abs(part["premium"].mean() - rate) < 0.03


def test_run_con_duplicados_entre_archivos_no_filtra_a_test(tmp_path):
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "processed"
    raw_dir.mkdir()
    red = make_raw(300, seed=1)
    pd.concat([red, red.iloc[:60]], ignore_index=True).to_csv(
        raw_dir / "winequality-red.csv", sep=";", index=False
    )
    make_raw(200, seed=2).to_csv(raw_dir / "winequality-white.csv", sep=";", index=False)

    stats = etl.run(raw_dir, out_dir)

    assert stats["tintos"]["duplicados_eliminados"] == 60
    assert stats["solapamiento"] == {
        "train_test": 0,
        "train_monitor_green": 0,
        "test_monitor_green": 0,
    }
    train = pd.read_csv(out_dir / split.TRAIN_FILE)
    test = pd.read_csv(out_dir / split.TEST_FILE)
    assert split.overlap(train, test) == 0
    assert "wine_type" not in train.columns


def test_csv_reales_sin_fuga_si_existen():
    paths = {
        name: config.PROCESSED_DIR / name
        for name in (split.TRAIN_FILE, split.TEST_FILE, split.MONITOR_GREEN_FILE)
    }
    if not all(path.exists() for path in paths.values()):
        pytest.skip("Los CSV procesados no existen: ejecuta `make data` y `make etl`.")
    train, test, green = (pd.read_csv(path) for path in paths.values())
    assert split.overlap(train, test) == 0
    assert split.overlap(train, green) == 0
    assert split.overlap(test, green) == 0
    for frame in (train, test, green):
        assert not frame.duplicated(subset=config.FEATURES).any()
        assert list(frame.columns) == etl.OUTPUT_COLUMNS
