# Imagen de wine-monitor. El contexto de build es la raíz del repositorio, para poder
# copiar los mismos manifiestos que usa la terminal (un solo origen para el HPA y el Job):
#   docker build -f monitor/Dockerfile -t wine-monitor:local .
# monitor/requirements.txt es la salida de pip freeze en python:3.14-slim.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY monitor/requirements.txt monitor/requirements.txt
RUN pip install --root-user-action=ignore -r monitor/requirements.txt

RUN useradd --create-home --uid 10001 app
COPY --chown=app:app monitor/ monitor/
# Los manifiestos que el monitor aplica: el HPA y la plantilla del Job de carga.
COPY --chown=app:app k8s/hpa/hpa.yaml k8s/hpa/hpa.yaml
COPY --chown=app:app k8s/load/job.yaml k8s/load/job.yaml
USER app

EXPOSE 8000

CMD ["uvicorn", "monitor.main:app", "--host", "0.0.0.0", "--port", "8000"]
