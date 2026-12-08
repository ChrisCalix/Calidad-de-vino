"""Descarga los dos CSV de Wine Quality (UCI, id 186) y verifica su SHA-256.

Uso:
    PYTHONPATH=src python -m wine.data.download            # descarga y verifica
    PYTHONPATH=src python -m wine.data.download --record   # fija checksums nuevos

Los checksums esperados viven en data/processed/checksums.json y se versionan:
si UCI cambia un archivo, la descarga falla en vez de entrenar con otros datos.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

from wine import config

BASE_URL = "https://archive.ics.uci.edu/ml/machine-learning-databases/wine-quality"
FILES: dict[str, str] = {
    "red": "winequality-red.csv",
    "white": "winequality-white.csv",
}
CHECKSUMS_PATH = config.PROCESSED_DIR / "checksums.json"
TIMEOUT_S = 60


class ChecksumError(RuntimeError):
    """El archivo descargado no coincide con el checksum versionado."""


def raw_path(kind: str) -> Path:
    return config.RAW_DIR / FILES[kind]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "wine-mlops"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        dest.write_bytes(response.read())


def load_checksums(path: Path = CHECKSUMS_PATH) -> dict[str, str]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def verify(path: Path, expected: dict[str, str]) -> str:
    """Devuelve el SHA-256 de `path` o falla si no coincide con el esperado."""
    actual = sha256_of(path)
    if path.name not in expected:
        raise ChecksumError(
            f"{path.name}: no hay checksum en {CHECKSUMS_PATH.name}. "
            "Ejecuta la descarga con --record para fijarlo."
        )
    if actual != expected[path.name]:
        raise ChecksumError(
            f"{path.name}: SHA-256 {actual} no coincide con el esperado {expected[path.name]}."
        )
    return actual


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="vuelve a descargar aunque exista")
    parser.add_argument(
        "--record", action="store_true", help="escribe los checksums de lo descargado"
    )
    args = parser.parse_args(argv)

    expected = load_checksums()
    recorded: dict[str, str] = {}
    for kind, filename in FILES.items():
        dest = raw_path(kind)
        if args.force or not dest.exists():
            url = f"{BASE_URL}/{filename}"
            print(f"descargando {url}")
            fetch(url, dest)
        if args.record:
            recorded[filename] = sha256_of(dest)
            print(f"{filename}: sha256 {recorded[filename]} (registrado)")
        else:
            print(f"{filename}: sha256 {verify(dest, expected)} OK")

    if args.record:
        CHECKSUMS_PATH.parent.mkdir(parents=True, exist_ok=True)
        CHECKSUMS_PATH.write_text(
            json.dumps(recorded, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"checksums escritos en {CHECKSUMS_PATH.relative_to(config.ROOT_DIR)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
