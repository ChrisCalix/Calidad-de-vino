"""wine-monitor: estado y acciones del clúster para la interfaz web.

El navegador no puede hablar con la API de Kubernetes; este servicio lo hace por él, con
su propia ServiceAccount y permisos mínimos (k8s/monitor/rbac.yaml). Es una demo local:
no lleva login y solo se llega a él a través del nginx de la UI.

Toda llamada a Kubernetes pasa por `TracedKube.call`, que la anota en la traza de la
petición (verbo, ruta REST, comando kubectl equivalente, código y duración). Esa traza
viaja en el campo `trace` de cada respuesta, también en las de error.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Protocol
from urllib.parse import urlencode

import yaml
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("uvicorn.error")

NAMESPACE = os.environ.get("NAMESPACE", "wine-mlops")
APP = "wine-api"
APP_SELECTOR = f"app={APP}"
LOAD_SELECTOR = "app=wine-load"
MANIFESTS = Path(os.environ.get("MANIFESTS_DIR", Path(__file__).resolve().parent.parent / "k8s"))
HPA_MANIFEST = "k8s/hpa/hpa.yaml"
JOB_MANIFEST = "k8s/load/job.yaml"

MIN_REPLICAS = 2
# Límites de la carga: lo que cabe en la memoria de Docker Desktop (128Mi por pod de carga).
LOAD_LIMITS = {
    "duration_seconds": {"min": 30, "max": 600, "default": 150},
    "threads": {"min": 1, "max": 16, "default": 8},
    "parallelism": {"min": 1, "max": 2, "default": 1},
}
# Margen que el Job añade a la duración antes de que Kubernetes lo detenga.
JOB_DEADLINE_MARGIN = 90
# load.py no atiende SIGTERM: sin esto, "Detener carga" seguiría cargando 30 s (el plazo
# de gracia por defecto) hasta que Kubernetes matara el pod.
LOAD_GRACE_SECONDS = 2
# Un pod Running que lleva más de esto sin quedar listo merece un aviso.
NOT_READY_WARNING_SECONDS = 45

NS_CORE = f"/api/v1/namespaces/{NAMESPACE}"
NS_APPS = f"/apis/apps/v1/namespaces/{NAMESPACE}"
NS_BATCH = f"/apis/batch/v1/namespaces/{NAMESPACE}"
NS_HPA = f"/apis/autoscaling/v2/namespaces/{NAMESPACE}"
NS_METRICS = f"/apis/metrics.k8s.io/v1beta1/namespaces/{NAMESPACE}"
K = f"kubectl -n {NAMESPACE}"

POD_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")


class KubeError(Exception):
    """La API de Kubernetes respondió con error (status 0 = no se pudo conectar)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class MonitorError(Exception):
    """Error propio del monitor que se devuelve tal cual al cliente."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class Transport(Protocol):
    def request(
        self,
        verb: str,
        path: str,
        query: dict[str, str] | None,
        body: Any,
        content_type: str | None,
    ) -> tuple[int, Any]: ...


class ClusterTransport:
    """Cliente oficial de Kubernetes con la configuración del pod (ServiceAccount)."""

    def __init__(self) -> None:
        from kubernetes import client, config

        try:
            config.load_incluster_config()
        except config.ConfigException:
            # Solo para desarrollo fuera del clúster.
            config.load_kube_config()
        self._api = client.ApiClient()

    def request(
        self,
        verb: str,
        path: str,
        query: dict[str, str] | None,
        body: Any,
        content_type: str | None,
    ) -> tuple[int, Any]:
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = content_type or "application/json"
        try:
            method, url, headers, payload, post_params = self._api.param_serialize(
                method=verb,
                resource_path=path,
                query_params=list((query or {}).items()),
                header_params=headers,
                body=body,
                auth_settings=["BearerToken"],
            )
            response = self._api.call_api(
                method, url, header_params=headers, body=payload, post_params=post_params, _request_timeout=5
            )
            response.read()
            status, raw = response.status, response.data
        except Exception as error:
            status = getattr(error, "status", None)
            if not status:
                raise KubeError(0, f"{type(error).__name__}: {error}") from error
            raw = getattr(error, "body", None) or b""
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            data = {"message": text.strip()}
        if not 200 <= status <= 299:
            message = data.get("message") if isinstance(data, dict) else None
            raise KubeError(status, str(message or text.strip() or f"HTTP {status}"))
        return status, data


class TracedKube:
    """Único punto por el que el monitor llama a Kubernetes; anota cada llamada."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self.trace: list[dict[str, Any]] = []

    def call(
        self,
        verb: str,
        path: str,
        kubectl: str,
        *,
        query: dict[str, str] | None = None,
        body: Any = None,
        content_type: str | None = None,
    ) -> Any:
        entry: dict[str, Any] = {
            "verb": verb,
            "path": path + (f"?{urlencode(query)}" if query else ""),
            "kubectl": kubectl,
            "status": None,
            "duration_ms": None,
        }
        self.trace.append(entry)
        start = time.perf_counter()
        try:
            status, data = self._transport.request(verb, path, query, body, content_type)
        except KubeError as error:
            entry["status"] = error.status
            entry["error"] = error.message
            raise
        else:
            entry["status"] = status
            return data
        finally:
            entry["duration_ms"] = round((time.perf_counter() - start) * 1000, 1)
            logger.info(
                "k8s %s %s -> %s en %s ms | %s",
                verb,
                entry["path"],
                entry["status"],
                entry["duration_ms"],
                kubectl,
            )

    def attempt(self, *args: Any, **kwargs: Any) -> tuple[Any, KubeError | None]:
        """Como `call`, pero devuelve el error en vez de lanzarlo."""
        try:
            return self.call(*args, **kwargs), None
        except KubeError as error:
            return None, error


# ── utilidades ──────────────────────────────────────────────────────────────────────


def now() -> datetime:
    return datetime.now(UTC)


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def seconds_since(value: str | None) -> int | None:
    moment = parse_time(value)
    return None if moment is None else max(int((now() - moment).total_seconds()), 0)


def cpu_millicores(quantity: str) -> int:
    """Cantidad de CPU de Kubernetes ("12345678n", "250m", "1") a milicores."""
    units = {"n": 1e-6, "u": 1e-3, "m": 1.0}
    if quantity and quantity[-1] in units:
        return round(float(quantity[:-1]) * units[quantity[-1]])
    return round(float(quantity) * 1000)


def memory_mi(quantity: str) -> int:
    """Cantidad de memoria de Kubernetes ("228Mi", "233472Ki", bytes) a Mi."""
    units = {"Ki": 1 / 1024, "Mi": 1.0, "Gi": 1024.0, "k": 1e3 / 2**20, "M": 1e6 / 2**20, "G": 1e9 / 2**20}
    for suffix, factor in units.items():
        if quantity.endswith(suffix):
            return round(float(quantity[: -len(suffix)]) * factor)
    return round(float(quantity) / 2**20)


def load_manifest(relative: str) -> str:
    return (MANIFESTS / relative.removeprefix("k8s/")).read_text(encoding="utf-8")


def hpa_manifest() -> dict[str, Any]:
    return yaml.safe_load(load_manifest(HPA_MANIFEST))


def manual_max_replicas() -> int:
    """Tope del escalado manual: MAX_MANUAL_REPLICAS o, si no, el máximo del HPA."""
    configured = os.environ.get("MAX_MANUAL_REPLICAS")
    return int(configured) if configured else int(hpa_manifest()["spec"]["maxReplicas"])


def aviso(level: str, code: str, message: str) -> dict[str, str]:
    return {"level": level, "code": code, "message": message}


# ── lecturas ────────────────────────────────────────────────────────────────────────


def get_deployment(kube: TracedKube) -> tuple[Any, KubeError | None]:
    return kube.attempt("GET", f"{NS_APPS}/deployments/{APP}", f"{K} get deployment {APP}")


def get_hpa(kube: TracedKube) -> tuple[Any, KubeError | None]:
    return kube.attempt("GET", f"{NS_HPA}/horizontalpodautoscalers/{APP}", f"{K} get hpa {APP}")


def list_load_jobs(kube: TracedKube) -> list[dict[str, Any]]:
    data = kube.call(
        "GET",
        f"{NS_BATCH}/jobs",
        f"{K} get jobs -l {LOAD_SELECTOR}",
        query={"labelSelector": LOAD_SELECTOR},
    )
    return data.get("items", [])


def job_is_active(job: dict[str, Any]) -> bool:
    if job["metadata"].get("deletionTimestamp"):
        return False
    finished = {"Complete", "Failed"}
    return not any(
        c.get("type") in finished and c.get("status") == "True"
        for c in job.get("status", {}).get("conditions", [])
    )


def describe_load(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    active = [job for job in jobs if job_is_active(job)]
    if not active:
        return {"active": False}
    job = active[0]
    env = {
        item["name"]: item.get("value")
        for item in job["spec"]["template"]["spec"]["containers"][0].get("env", [])
    }
    duration = int(float(env.get("LOAD_SECONDS") or 0))
    started_at = job.get("status", {}).get("startTime") or job["metadata"].get("creationTimestamp")
    elapsed = seconds_since(started_at) or 0
    return {
        "active": True,
        "name": job["metadata"]["name"],
        "started_at": started_at,
        "duration_seconds": duration,
        "threads": int(env.get("LOAD_THREADS") or 0),
        "parallelism": job["spec"].get("parallelism", 1),
        "elapsed_seconds": elapsed,
        "remaining_seconds": max(duration - elapsed, 0),
    }


def describe_deployment(deployment: dict[str, Any]) -> dict[str, Any]:
    status = deployment.get("status", {})
    return {
        "name": deployment["metadata"]["name"],
        "image": deployment["spec"]["template"]["spec"]["containers"][0]["image"],
        "desired": deployment["spec"].get("replicas", 0),
        "current": status.get("replicas", 0),
        "ready": status.get("readyReplicas", 0),
        "available": status.get("availableReplicas", 0),
    }


def describe_pod(pod: dict[str, Any], usage: dict[str, dict[str, int]]) -> dict[str, Any]:
    meta, status = pod["metadata"], pod.get("status", {})
    conditions = {c["type"]: c for c in status.get("conditions", [])}
    containers = status.get("containerStatuses", [])
    terminating = bool(meta.get("deletionTimestamp"))
    waiting = next(
        (c["state"]["waiting"].get("reason") for c in containers if c.get("state", {}).get("waiting")),
        None,
    )
    scheduled = conditions.get("PodScheduled", {})
    pending_reason = None
    if status.get("phase") == "Pending" and scheduled.get("status") == "False":
        pending_reason = scheduled.get("message") or scheduled.get("reason")
    name = meta["name"]
    return {
        "name": name,
        "phase": status.get("phase", "Unknown"),
        # Lo mismo que muestra la columna STATUS de kubectl get pods.
        "status": "Terminating" if terminating else (waiting or status.get("phase", "Unknown")),
        "ready": conditions.get("Ready", {}).get("status") == "True" and not terminating,
        "restarts": sum(c.get("restartCount", 0) for c in containers),
        "created_at": meta.get("creationTimestamp"),
        "age_seconds": seconds_since(meta.get("creationTimestamp")),
        "node": pod.get("spec", {}).get("nodeName"),
        "cpu_millicores": usage.get(name, {}).get("cpu"),
        "memory_mi": usage.get(name, {}).get("memory"),
        "terminating": terminating,
        "pending_reason": pending_reason,
    }


def describe_behavior(rules: dict[str, Any] | None) -> dict[str, Any]:
    rules = rules or {}
    return {
        "stabilization_window_seconds": rules.get("stabilizationWindowSeconds"),
        "policies": [
            {"type": p.get("type"), "value": p.get("value"), "period_seconds": p.get("periodSeconds")}
            for p in rules.get("policies", [])
        ],
    }


def describe_hpa(hpa: dict[str, Any]) -> dict[str, Any]:
    spec, status = hpa["spec"], hpa.get("status", {})
    target = next(
        (
            m["resource"]["target"].get("averageUtilization")
            for m in spec.get("metrics", [])
            if m.get("type") == "Resource" and m["resource"]["name"] == "cpu"
        ),
        None,
    )
    current = next(
        (
            m["resource"]["current"].get("averageUtilization")
            for m in status.get("currentMetrics") or []
            if m.get("type") == "Resource" and m["resource"]["name"] == "cpu"
        ),
        None,
    )
    behavior = spec.get("behavior", {})
    return {
        "exists": True,
        "min_replicas": spec.get("minReplicas", 1),
        "max_replicas": spec["maxReplicas"],
        "target_cpu_percent": target,
        "current_cpu_percent": current,
        "current_replicas": status.get("currentReplicas"),
        "desired_replicas": status.get("desiredReplicas"),
        "last_scale_time": status.get("lastScaleTime"),
        "conditions": [
            {
                "type": c.get("type"),
                "status": c.get("status"),
                "reason": c.get("reason"),
                "message": c.get("message"),
            }
            for c in status.get("conditions", [])
        ],
        "behavior": {
            "scale_up": describe_behavior(behavior.get("scaleUp")),
            "scale_down": describe_behavior(behavior.get("scaleDown")),
        },
    }


def read_status(kube: TracedKube) -> dict[str, Any]:
    avisos: list[dict[str, str]] = []

    deployment, error = get_deployment(kube)
    if error is not None:
        if error.status == 404:
            avisos.append(aviso("error", "deployment_missing", f"No existe el Deployment {APP}. Ejecuta scripts/k8s_up.sh."))
        else:
            avisos.append(aviso("error", "kube_api", f"No se pudo leer el Deployment: {error.message}"))

    pods_data, error = kube.attempt(
        "GET", f"{NS_CORE}/pods", f"{K} get pods -l {APP_SELECTOR}", query={"labelSelector": APP_SELECTOR}
    )
    if error is not None:
        avisos.append(aviso("error", "kube_api", f"No se pudieron listar los pods: {error.message}"))

    metrics, metrics_error = kube.attempt(
        "GET", f"{NS_METRICS}/pods", f"{K} top pods -l {APP_SELECTOR}", query={"labelSelector": APP_SELECTOR}
    )
    usage: dict[str, dict[str, int]] = {}
    for item in (metrics or {}).get("items", []):
        containers = item.get("containers", [])
        usage[item["metadata"]["name"]] = {
            "cpu": sum(cpu_millicores(c["usage"]["cpu"]) for c in containers),
            "memory": sum(memory_mi(c["usage"]["memory"]) for c in containers),
        }

    pods = sorted(
        (describe_pod(pod, usage) for pod in (pods_data or {}).get("items", [])),
        key=lambda pod: (pod["created_at"] or "", pod["name"]),
    )
    ready_pods = [pod for pod in pods if pod["ready"]]

    if metrics_error is not None:
        avisos.append(
            aviso(
                "error",
                "metrics_unavailable",
                "metrics-server no responde: no hay CPU ni memoria de los pods y el HPA no puede "
                f"escalar. Revisa: kubectl -n kube-system get pods -l k8s-app=metrics-server ({metrics_error.message})",
            )
        )
    elif ready_pods and not any(pod["name"] in usage for pod in ready_pods):
        avisos.append(
            aviso(
                "warn",
                "metrics_empty",
                "metrics-server todavía no tiene datos de los pods (tarda unos 30 s tras arrancar).",
            )
        )

    for pod in pods:
        if pod["terminating"]:
            continue
        if pod["phase"] == "Pending" and pod["pending_reason"]:
            avisos.append(aviso("error", "pod_pending", f"El pod {pod['name']} está Pending: {pod['pending_reason']}"))
        elif (
            pod["phase"] == "Running"
            and not pod["ready"]
            and (pod["age_seconds"] or 0) > NOT_READY_WARNING_SECONDS
        ):
            avisos.append(
                aviso(
                    "error",
                    "pod_not_ready",
                    f"El pod {pod['name']} lleva {pod['age_seconds']} s sin quedar listo: /ready no da 200. "
                    "Lo habitual es que MLflow no responda y el pod no pueda descargar el modelo "
                    "(docker compose up -d mlflow).",
                )
            )

    hpa_data, error = get_hpa(kube)
    if hpa_data is not None:
        hpa = describe_hpa(hpa_data)
        if hpa["current_cpu_percent"] is None:
            reason = next(
                (c["message"] for c in hpa["conditions"] if c["type"] == "ScalingActive" and c["status"] == "False"),
                "el HPA acaba de crearse o metrics-server no entrega datos",
            )
            avisos.append(
                aviso("warn", "hpa_unknown", f"El HPA muestra la CPU en <unknown> y no puede escalar: {reason}")
            )
    else:
        hpa = {"exists": False}
        if error is not None and error.status == 404:
            avisos.append(
                aviso("warn", "hpa_missing", "El HPA no existe: el autoescalado está apagado (escalado manual).")
            )
        elif error is not None:
            avisos.append(aviso("error", "kube_api", f"No se pudo leer el HPA: {error.message}"))

    try:
        load = describe_load(list_load_jobs(kube))
    except KubeError as error:
        load = {"active": False}
        avisos.append(aviso("error", "kube_api", f"No se pudieron listar los Jobs de carga: {error.message}"))

    return {
        "server_time": now().isoformat().replace("+00:00", "Z"),
        "namespace": NAMESPACE,
        "deployment": describe_deployment(deployment) if deployment else None,
        "pods": pods,
        "hpa": hpa,
        "load": load,
        "avisos": avisos,
        "limits": {
            "manual_replicas": {"min": MIN_REPLICAS, "max": manual_max_replicas()},
            "load": LOAD_LIMITS,
        },
    }


EVENT_KINDS = {"HorizontalPodAutoscaler", "Deployment", "ReplicaSet", "Pod"}


def read_events(kube: TracedKube, limit: int = 60) -> list[dict[str, Any]]:
    data = kube.call("GET", f"{NS_CORE}/events", f"{K} get events --sort-by=.lastTimestamp")
    events = []
    for item in data.get("items", []):
        involved = item.get("involvedObject", {})
        if involved.get("kind") not in EVENT_KINDS or not involved.get("name", "").startswith(APP):
            continue
        moment = item.get("lastTimestamp") or item.get("eventTime") or item["metadata"].get("creationTimestamp")
        events.append(
            {
                "time": moment,
                "type": item.get("type"),
                "reason": item.get("reason"),
                "kind": involved.get("kind"),
                "object": involved.get("name"),
                "message": item.get("message"),
                "count": item.get("count", 1),
            }
        )
    events.sort(key=lambda event: parse_time(event["time"]) or now(), reverse=True)
    return events[:limit]


# ── acciones ────────────────────────────────────────────────────────────────────────


class LoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_seconds: int = Field(
        default=LOAD_LIMITS["duration_seconds"]["default"],
        ge=LOAD_LIMITS["duration_seconds"]["min"],
        le=LOAD_LIMITS["duration_seconds"]["max"],
    )
    threads: int = Field(
        default=LOAD_LIMITS["threads"]["default"],
        ge=LOAD_LIMITS["threads"]["min"],
        le=LOAD_LIMITS["threads"]["max"],
    )
    parallelism: int = Field(
        default=LOAD_LIMITS["parallelism"]["default"],
        ge=LOAD_LIMITS["parallelism"]["min"],
        le=LOAD_LIMITS["parallelism"]["max"],
    )


class HpaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class ScaleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replicas: int


def build_load_job(image: str, request: LoadRequest) -> dict[str, Any]:
    """El Job de la etapa 4 (k8s/load/job.yaml) con sus marcadores sustituidos."""
    text = (
        load_manifest(JOB_MANIFEST)
        .replace("__IMAGEN__", image)
        .replace("__DURACION__", str(request.duration_seconds))
        .replace("__HILOS__", str(request.threads))
        .replace("__LIMITE__", str(request.duration_seconds + JOB_DEADLINE_MARGIN))
    )
    job = yaml.safe_load(text)
    job["spec"]["parallelism"] = request.parallelism
    job["spec"]["completions"] = request.parallelism
    job["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] = LOAD_GRACE_SECONDS
    return job


def start_load(kube: TracedKube, request: LoadRequest) -> dict[str, Any]:
    current = describe_load(list_load_jobs(kube))
    if current["active"]:
        raise MonitorError(
            409,
            f"Ya hay una carga en curso ({current['name']}, le quedan {current['remaining_seconds']} s). "
            "Espera a que termine o detenla.",
        )
    deployment = kube.call(
        "GET",
        f"{NS_APPS}/deployments/{APP}",
        f"{K} get deployment {APP} -o jsonpath='{{.spec.template.spec.containers[0].image}}'",
    )
    image = deployment["spec"]["template"]["spec"]["containers"][0]["image"]
    created = kube.call(
        "POST",
        f"{NS_BATCH}/jobs",
        f"{K} create -f {JOB_MANIFEST}  # imagen={image} LOAD_SECONDS={request.duration_seconds} "
        f"LOAD_THREADS={request.threads} parallelism={request.parallelism}",
        body=build_load_job(image, request),
    )
    return {
        "job": created["metadata"]["name"],
        "image": image,
        "duration_seconds": request.duration_seconds,
        "threads": request.threads,
        "parallelism": request.parallelism,
    }


def stop_load(kube: TracedKube) -> dict[str, Any]:
    active = [job["metadata"]["name"] for job in list_load_jobs(kube) if job_is_active(job)]
    if not active:
        raise MonitorError(404, "No hay ninguna carga en curso.")
    for name in active:
        # Background: borra también los pods del Job, como hace kubectl delete job.
        kube.call(
            "DELETE",
            f"{NS_BATCH}/jobs/{name}",
            f"{K} delete job {name}",
            query={"propagationPolicy": "Background"},
        )
    return {"stopped": active}


def delete_pod(kube: TracedKube, name: str) -> dict[str, Any]:
    if not POD_NAME_RE.match(name):
        raise MonitorError(400, f"'{name}' no es un nombre de pod válido.")
    pod = kube.call("GET", f"{NS_CORE}/pods/{name}", f"{K} get pod {name} --show-labels")
    # RBAC no filtra por etiqueta: la comprobación de que el pod es de wine-api va aquí.
    if pod["metadata"].get("labels", {}).get("app") != APP:
        raise MonitorError(403, f"El pod {name} no pertenece a {APP} (etiqueta {APP_SELECTOR}); no se borra.")
    kube.call("DELETE", f"{NS_CORE}/pods/{name}", f"{K} delete pod {name}")
    return {"deleted": name}


def set_hpa(kube: TracedKube, enabled: bool) -> dict[str, Any]:
    if enabled:
        _, error = kube.attempt(
            "POST",
            f"{NS_HPA}/horizontalpodautoscalers",
            f"kubectl apply -f {HPA_MANIFEST}",
            body=hpa_manifest(),
        )
        if error is not None and error.status != 409:
            raise error
        return {"enabled": True, "changed": error is None}
    _, error = kube.attempt(
        "DELETE", f"{NS_HPA}/horizontalpodautoscalers/{APP}", f"{K} delete hpa {APP}"
    )
    if error is not None and error.status != 404:
        raise error
    return {"enabled": False, "changed": error is None}


def scale(kube: TracedKube, replicas: int) -> dict[str, Any]:
    maximum = manual_max_replicas()
    if not MIN_REPLICAS <= replicas <= maximum:
        raise MonitorError(422, f"Las réplicas deben estar entre {MIN_REPLICAS} y {maximum}; llegó {replicas}.")
    hpa, error = get_hpa(kube)
    if hpa is not None:
        raise MonitorError(
            409,
            "El HPA está activo y desharía el cambio en segundos: apágalo antes de escalar a mano.",
        )
    if error is not None and error.status != 404:
        raise error
    kube.call(
        "PATCH",
        f"{NS_APPS}/deployments/{APP}/scale",
        f"{K} scale deployment {APP} --replicas={replicas}",
        body={"spec": {"replicas": replicas}},
        content_type="application/merge-patch+json",
    )
    return {"replicas": replicas}


# ── aplicación ──────────────────────────────────────────────────────────────────────


def traced_kube(request: Request) -> TracedKube:
    """Una traza nueva por petición; queda en request.state para las respuestas de error."""
    request.state.kube = TracedKube(request.app.state.transport)
    return request.state.kube


Traced = Annotated[TracedKube, Depends(traced_kube)]


def create_app(transport: Transport | None = None) -> FastAPI:
    """Construye la aplicación; `transport` se sustituye en las pruebas."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.transport is None:
            app.state.transport = ClusterTransport()
        yield

    app = FastAPI(title="wine-monitor", lifespan=lifespan)
    app.state.transport = transport

    def trace_of(request: Request) -> list[dict[str, Any]]:
        traced = getattr(request.state, "kube", None)
        return traced.trace if traced else []

    def failure(request: Request, status: int, detail: Any) -> JSONResponse:
        return JSONResponse(status_code=status, content={"detail": detail, "trace": trace_of(request)})

    @app.exception_handler(MonitorError)
    async def on_monitor_error(request: Request, error: MonitorError) -> JSONResponse:
        return failure(request, error.status, error.detail)

    @app.exception_handler(KubeError)
    async def on_kube_error(request: Request, error: KubeError) -> JSONResponse:
        # Se conserva el código de Kubernetes (404, 403...); sin conexión es un 502.
        return failure(request, error.status or 502, f"Kubernetes respondió: {error.message}")

    @app.exception_handler(RequestValidationError)
    async def on_validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        detail = [
            {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]} for item in error.errors()
        ]
        return failure(request, 422, detail)

    @app.exception_handler(StarletteHTTPException)
    async def on_http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        return failure(request, error.status_code, error.detail)

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "trace": []}

    @app.get("/monitor/status")
    def status(traced: Traced) -> dict[str, Any]:
        return {**read_status(traced), "trace": traced.trace}

    @app.get("/monitor/events")
    def events(traced: Traced) -> dict[str, Any]:
        return {"events": read_events(traced), "trace": traced.trace}

    @app.post("/monitor/load", status_code=201)
    def post_load(body: LoadRequest, traced: Traced) -> dict[str, Any]:
        return {**start_load(traced, body), "trace": traced.trace}

    @app.delete("/monitor/load")
    def delete_load(traced: Traced) -> dict[str, Any]:
        return {**stop_load(traced), "trace": traced.trace}

    @app.delete("/monitor/pods/{name}")
    def delete_pod_endpoint(name: str, traced: Traced) -> dict[str, Any]:
        return {**delete_pod(traced, name), "trace": traced.trace}

    @app.put("/monitor/hpa")
    def put_hpa(body: HpaRequest, traced: Traced) -> dict[str, Any]:
        return {**set_hpa(traced, body.enabled), "trace": traced.trace}

    @app.put("/monitor/scale")
    def put_scale(body: ScaleRequest, traced: Traced) -> dict[str, Any]:
        return {**scale(traced, body.replicas), "trace": traced.trace}

    return app


app = create_app()
