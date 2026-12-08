PYTHON ?= .venv/bin/python
export PYTHONPATH := src
export MLFLOW_TRACKING_URI ?= http://localhost:5678

.PHONY: data etl sweep register versions promote test lint

data:  ## Descarga los CSV de UCI y verifica su SHA-256
	$(PYTHON) -m wine.data.download

etl:  ## Limpia, deduplica y divide los datos
	$(PYTHON) -m wine.data.etl

sweep:  ## Entrena todas las variantes de experiments/sweep.yaml
	$(PYTHON) -m wine.train.sweep

register:  ## Registra el mejor run de cada variante y asigna champion y challenger
	$(PYTHON) -m wine.train.register register

versions:  ## Lista las versiones registradas con alias, run y métrica
	$(PYTHON) -m wine.train.register list

promote:  ## Promueve challenger a champion (el champion anterior pasa a challenger)
	$(PYTHON) -m wine.train.register promote

test:
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check src tests api scripts
