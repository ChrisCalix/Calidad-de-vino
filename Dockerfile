# Imagen de la API. NO contiene el modelo: lo descarga del Model Registry de MLflow
# al arrancar, según MODEL_URI y MLFLOW_TRACKING_URI.
# La versión de Python es la de .python-version.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# Las dependencias van antes que el código: cambiar el código no reinstala nada.
COPY requirements.txt .
RUN pip install --root-user-action=ignore -r requirements.txt

# Usuario sin privilegios; su home es escribible para la caché de artefactos de MLflow.
RUN useradd --create-home --uid 10001 app
COPY --chown=app:app src/ src/
COPY --chown=app:app api/ api/
USER app

EXPOSE 8000

# Liveness: /health responde aunque el modelo todavía no esté cargado.
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
