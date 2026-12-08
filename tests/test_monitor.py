"""Pruebas de wine-monitor con la API de Kubernetes simulada: no necesitan clúster."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from monitor import main
from monitor.main import KubeError, create_app

NS = "wine-mlops"
NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
IMAGE = "wine-api:local-abc123def456"
POD_A = "wine-api-7795b6f954-h2rb7"
POD_B = "wine-api-7795b6f954-x8fq7"

PODS = f"/api/v1/namespaces/{NS}/pods"
DEPLOYMENT = f"/apis/apps/v1/namespaces/{NS}/deployments/wine-api"
METRICS = f"/apis/metrics.k8s.io/v1beta1/namespaces/{NS}/pods"
HPAS = f"/apis/autoscaling/v2/namespaces/{NS}/horizontalpodautoscalers"
HPA = f"{HPAS}/wine-api"
JOBS = f"/apis/batch/v1/namespaces/{NS}/jobs"
EVENTS = f"/api/v1/namespaces/{NS}/events"


def ago(seconds: int) -> str:
    return (NOW - timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def pod(name: str, *, app: str = "wine-api", ready: bool = True, age: int = 600, **extra: Any) -> dict:
    return {
        "metadata": {"name": name, "labels": {"app": app}, "creationTimestamp": ago(age), **extra},
        "spec": {"nodeName": "desktop-worker"},
        "status": {
            "phase": "Running",
            "conditions": [{"type": "Ready", "status": "True" if ready else "False"}],
            "containerStatuses": [{"restartCount": 0, "state": {"running": {}}}],
        },
    }


def pod_metrics(name: str, cpu: str = "14000000n", memory: str = "233472Ki") -> dict:
    return {"metadata": {"name": name}, "containers": [{"usage": {"cpu": cpu, "memory": memory}}]}


def hpa_object(current_cpu: int | None = 4) -> dict:
    metrics = (
        [{"type": "Resource", "resource": {"name": "cpu", "current": {"averageUtilization": current_cpu}}}]
        if current_cpu is not None
        else None
    )
    return {
        "metadata": {"name": "wine-api"},
        "spec": {
            "minReplicas": 2,
            "maxReplicas": 3,
            "metrics": [
                {
                    "type": "Resource",
                    "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 60}},
                }
            ],
            "behavior": {
                "scaleUp": {
                    "stabilizationWindowSeconds": 0,
                    "policies": [{"type": "Pods", "value": 1, "periodSeconds": 30}],
                },
                "scaleDown": {
                    "stabilizationWindowSeconds": 60,
                    "policies": [{"type": "Pods", "value": 1, "periodSeconds": 30}],
                },
            },
        },
        "status": {
            "currentReplicas": 2,
            "desiredReplicas": 2,
            "currentMetrics": metrics,
            "lastScaleTime": ago(900),
            "conditions": [
                {"type": "AbleToScale", "status": "True", "reason": "ReadyForNewScale", "message": "ok"},
                {
                    "type": "ScalingActive",
                    "status": "True" if current_cpu is not None else "False",
                    "reason": "ValidMetricFound" if current_cpu is not None else "FailedGetResourceMetric",
                    "message": "ok" if current_cpu is not None else "failed to get cpu utilization",
                },
            ],
        },
    }


def load_job(name: str = "wine-load-abcde", *, started: int = 50, finished: bool = False) -> dict:
    return {
        "metadata": {"name": name, "creationTimestamp": ago(started)},
        "spec": {
            "parallelism": 1,
            "template": {
                "spec": {
                    "containers": [
                        {
                            "env": [
                                {"name": "LOAD_SECONDS", "value": "150"},
                                {"name": "LOAD_THREADS", "value": "8"},
                            ]
                        }
                    ]
                }
            },
        },
        "status": {
            "startTime": ago(started),
            "conditions": [{"type": "Complete", "status": "True"}] if finished else [],
        },
    }


class FakeKube:
    """Transporte simulado: responde según (verbo, ruta) y recuerda cada llamada."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.requests: list[dict[str, Any]] = []
        self.routes: dict[tuple[str, str], Any] = {
            ("GET", DEPLOYMENT): {
                "metadata": {"name": "wine-api"},
                "spec": {"replicas": 2, "template": {"spec": {"containers": [{"image": IMAGE}]}}},
                "status": {"replicas": 2, "readyReplicas": 2, "availableReplicas": 2},
            },
            ("GET", PODS): {"items": [pod(POD_A), pod(POD_B, age=300)]},
            ("GET", METRICS): {"items": [pod_metrics(POD_A), pod_metrics(POD_B, cpu="12m", memory="228Mi")]},
            ("GET", HPA): hpa_object(),
            ("GET", JOBS): {"items": []},
            ("GET", EVENTS): {"items": []},
            ("GET", f"{PODS}/{POD_A}"): pod(POD_A),
            ("DELETE", f"{PODS}/{POD_A}"): {"kind": "Pod"},
            ("POST", JOBS): (201, {"metadata": {"name": "wine-load-x7k2p"}}),
            ("POST", HPAS): (201, hpa_object()),
            ("DELETE", HPA): {"kind": "Status"},
            ("PATCH", f"{DEPLOYMENT}/scale"): {"spec": {"replicas": 3}},
        }

    def request(self, verb: str, path: str, query: Any, body: Any, content_type: Any) -> tuple[int, Any]:
        self.calls.append((verb, path))
        self.requests.append({"verb": verb, "path": path, "query": query, "body": body, "content_type": content_type})
        answer = self.routes.get((verb, path), KubeError(404, f'"{path.rsplit("/", 1)[-1]}" not found'))
        if isinstance(answer, KubeError):
            raise answer
        return answer if isinstance(answer, tuple) else (200, answer)


@pytest.fixture
def kube(monkeypatch: pytest.MonkeyPatch) -> FakeKube:
    monkeypatch.setattr(main, "now", lambda: NOW)
    monkeypatch.delenv("MAX_MANUAL_REPLICAS", raising=False)
    return FakeKube()


@pytest.fixture
def client(kube: FakeKube) -> TestClient:
    return TestClient(create_app(kube))


def assert_trace_matches(body: dict, kube: FakeKube) -> None:
    """La traza contiene exactamente las llamadas hechas, en orden y completas."""
    assert [(t["verb"], t["path"].split("?")[0]) for t in body["trace"]] == kube.calls
    for entry in body["trace"]:
        assert set(entry) >= {"verb", "path", "kubectl", "status", "duration_ms"}
        assert entry["kubectl"].startswith("kubectl ")
        assert isinstance(entry["status"], int)
        assert entry["duration_ms"] >= 0


def kubectl_of(body: dict) -> list[str]:
    return [entry["kubectl"] for entry in body["trace"]]


# ── /healthz ───────────────────────────────────────────────────────────────────────


def test_healthz_sin_llamadas(client: TestClient, kube: FakeKube) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "trace": []}
    assert kube.calls == []


# ── /monitor/status ────────────────────────────────────────────────────────────────


def test_status_forma(client: TestClient, kube: FakeKube) -> None:
    body = client.get("/monitor/status").json()

    assert set(body) == {
        "server_time", "namespace", "deployment", "pods", "hpa", "load", "avisos", "limits", "trace",
    }
    assert body["deployment"] == {
        "name": "wine-api", "image": IMAGE, "desired": 2, "current": 2, "ready": 2, "available": 2,
    }
    assert [p["name"] for p in body["pods"]] == [POD_A, POD_B]
    first = body["pods"][0]
    assert first == {
        "name": POD_A, "phase": "Running", "status": "Running", "ready": True, "restarts": 0,
        "created_at": ago(600), "age_seconds": 600, "node": "desktop-worker",
        "cpu_millicores": 14, "memory_mi": 228, "terminating": False, "pending_reason": None,
    }
    hpa = body["hpa"]
    assert hpa["exists"] is True
    assert (hpa["min_replicas"], hpa["max_replicas"]) == (2, 3)
    assert (hpa["target_cpu_percent"], hpa["current_cpu_percent"]) == (60, 4)
    assert (hpa["current_replicas"], hpa["desired_replicas"]) == (2, 2)
    assert hpa["last_scale_time"] == ago(900)
    assert {c["type"] for c in hpa["conditions"]} == {"AbleToScale", "ScalingActive"}
    assert hpa["behavior"]["scale_down"] == {
        "stabilization_window_seconds": 60,
        "policies": [{"type": "Pods", "value": 1, "period_seconds": 30}],
    }
    assert body["load"] == {"active": False}
    assert body["avisos"] == []
    assert body["limits"]["manual_replicas"] == {"min": 2, "max": 3}


def test_status_traza_cinco_llamadas(client: TestClient, kube: FakeKube) -> None:
    body = client.get("/monitor/status").json()
    assert_trace_matches(body, kube)
    assert kubectl_of(body) == [
        "kubectl -n wine-mlops get deployment wine-api",
        "kubectl -n wine-mlops get pods -l app=wine-api",
        "kubectl -n wine-mlops top pods -l app=wine-api",
        "kubectl -n wine-mlops get hpa wine-api",
        "kubectl -n wine-mlops get jobs -l app=wine-load",
    ]
    assert body["trace"][1]["path"] == f"{PODS}?labelSelector=app%3Dwine-api"
    assert all(entry["status"] == 200 for entry in body["trace"])


def test_status_carga_en_curso(client: TestClient, kube: FakeKube) -> None:
    kube.routes[("GET", JOBS)] = {"items": [load_job("wine-load-old", finished=True), load_job(started=50)]}
    load = client.get("/monitor/status").json()["load"]
    assert load == {
        "active": True, "name": "wine-load-abcde", "started_at": ago(50), "duration_seconds": 150,
        "threads": 8, "parallelism": 1, "elapsed_seconds": 50, "remaining_seconds": 100,
    }


def test_status_sin_metrics_server_avisa_y_no_falla(client: TestClient, kube: FakeKube) -> None:
    kube.routes[("GET", METRICS)] = KubeError(503, "the server is currently unable to handle the request")
    kube.routes[("GET", HPA)] = hpa_object(current_cpu=None)
    response = client.get("/monitor/status")
    body = response.json()

    assert response.status_code == 200
    assert {a["code"] for a in body["avisos"]} == {"metrics_unavailable", "hpa_unknown"}
    assert body["pods"][0]["cpu_millicores"] is None
    assert body["hpa"]["current_cpu_percent"] is None
    failed = body["trace"][2]
    assert (failed["status"], failed["kubectl"]) == (503, "kubectl -n wine-mlops top pods -l app=wine-api")
    assert "unable to handle" in failed["error"]
    assert_trace_matches(body, kube)


def test_status_metricas_vacias(client: TestClient, kube: FakeKube) -> None:
    kube.routes[("GET", METRICS)] = {"items": []}
    avisos = client.get("/monitor/status").json()["avisos"]
    assert [a["code"] for a in avisos] == ["metrics_empty"]


def test_status_sin_hpa(client: TestClient, kube: FakeKube) -> None:
    del kube.routes[("GET", HPA)]
    body = client.get("/monitor/status").json()
    assert body["hpa"] == {"exists": False}
    assert [(a["level"], a["code"]) for a in body["avisos"]] == [("warn", "hpa_missing")]


def test_status_pod_pending_y_pod_que_no_queda_listo(client: TestClient, kube: FakeKube) -> None:
    pending = pod("wine-api-7795b6f954-pend1", ready=False, age=20)
    pending["status"] = {
        "phase": "Pending",
        "conditions": [
            {"type": "PodScheduled", "status": "False", "reason": "Unschedulable",
             "message": "0/3 nodes are available: 3 Insufficient memory."}
        ],
    }
    stuck = pod("wine-api-7795b6f954-stuck", ready=False, age=120)
    terminating = pod("wine-api-7795b6f954-bye00", deletionTimestamp=ago(2))
    kube.routes[("GET", PODS)] = {"items": [pod(POD_A), pending, stuck, terminating]}

    body = client.get("/monitor/status").json()
    by_code = {a["code"]: a["message"] for a in body["avisos"]}

    assert "Insufficient memory" in by_code["pod_pending"]
    assert "wine-api-7795b6f954-stuck" in by_code["pod_not_ready"] and "MLflow" in by_code["pod_not_ready"]
    gone = next(p for p in body["pods"] if p["name"].endswith("bye00"))
    assert (gone["terminating"], gone["status"], gone["ready"]) == (True, "Terminating", False)


# ── /monitor/events ────────────────────────────────────────────────────────────────


def test_events_filtra_y_ordena(client: TestClient, kube: FakeKube) -> None:
    def event(reason: str, kind: str, name: str, seconds: int) -> dict:
        return {
            "metadata": {"creationTimestamp": ago(seconds)},
            "lastTimestamp": ago(seconds),
            "type": "Normal",
            "reason": reason,
            "message": f"mensaje de {reason}",
            "involvedObject": {"kind": kind, "name": name},
        }

    kube.routes[("GET", EVENTS)] = {
        "items": [
            event("ScalingReplicaSet", "Deployment", "wine-api", 90),
            event("SuccessfulRescale", "HorizontalPodAutoscaler", "wine-api", 30),
            event("Created", "Pod", "wine-load-abcde-xyz", 10),
            event("Killing", "Pod", POD_A, 60),
        ]
    }
    body = client.get("/monitor/events").json()

    assert [e["reason"] for e in body["events"]] == ["SuccessfulRescale", "Killing", "ScalingReplicaSet"]
    assert body["events"][0] == {
        "time": ago(30), "type": "Normal", "reason": "SuccessfulRescale",
        "kind": "HorizontalPodAutoscaler", "object": "wine-api",
        "message": "mensaje de SuccessfulRescale", "count": 1,
    }
    assert kubectl_of(body) == ["kubectl -n wine-mlops get events --sort-by=.lastTimestamp"]
    assert_trace_matches(body, kube)


# ── carga ──────────────────────────────────────────────────────────────────────────


def test_load_crea_el_job_con_la_imagen_del_deployment(client: TestClient, kube: FakeKube) -> None:
    response = client.post("/monitor/load", json={"duration_seconds": 120, "threads": 6, "parallelism": 2})
    body = response.json()

    assert response.status_code == 201
    assert body["job"] == "wine-load-x7k2p" and body["image"] == IMAGE
    assert_trace_matches(body, kube)
    assert kube.calls == [("GET", JOBS), ("GET", DEPLOYMENT), ("POST", JOBS)]
    assert kubectl_of(body)[2] == (
        f"kubectl -n wine-mlops create -f k8s/load/job.yaml  # imagen={IMAGE} "
        "LOAD_SECONDS=120 LOAD_THREADS=6 parallelism=2"
    )
    assert body["trace"][2]["status"] == 201

    job = kube.requests[2]["body"]
    container = job["spec"]["template"]["spec"]["containers"][0]
    env = {item["name"]: item["value"] for item in container["env"]}
    assert job["metadata"]["generateName"] == "wine-load-" and "name" not in job["metadata"]
    assert container["image"] == IMAGE
    assert (env["LOAD_SECONDS"], env["LOAD_THREADS"]) == ("120", "6")
    assert (job["spec"]["parallelism"], job["spec"]["completions"]) == (2, 2)
    assert job["spec"]["activeDeadlineSeconds"] == 210
    assert job["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] == 2


def test_load_duplicada_409(client: TestClient, kube: FakeKube) -> None:
    kube.routes[("GET", JOBS)] = {"items": [load_job()]}
    response = client.post("/monitor/load", json={})
    body = response.json()

    assert response.status_code == 409
    assert "wine-load-abcde" in body["detail"]
    assert kube.calls == [("GET", JOBS)]
    assert_trace_matches(body, kube)


@pytest.mark.parametrize(
    "payload",
    [{"duration_seconds": 5}, {"duration_seconds": 6000}, {"threads": 500}, {"parallelism": 9}, {"otro": 1}],
)
def test_load_parametros_fuera_de_rango_422(client: TestClient, kube: FakeKube, payload: dict) -> None:
    response = client.post("/monitor/load", json=payload)
    assert response.status_code == 422
    assert response.json()["trace"] == []
    assert kube.calls == []


def test_detener_carga(client: TestClient, kube: FakeKube) -> None:
    kube.routes[("GET", JOBS)] = {"items": [load_job()]}
    kube.routes[("DELETE", f"{JOBS}/wine-load-abcde")] = {"kind": "Status"}
    body = client.delete("/monitor/load").json()

    assert body["stopped"] == ["wine-load-abcde"]
    assert kubectl_of(body)[1] == "kubectl -n wine-mlops delete job wine-load-abcde"
    assert body["trace"][1]["path"] == f"{JOBS}/wine-load-abcde?propagationPolicy=Background"
    assert_trace_matches(body, kube)


def test_detener_carga_sin_carga_404(client: TestClient, kube: FakeKube) -> None:
    response = client.delete("/monitor/load")
    assert response.status_code == 404
    assert_trace_matches(response.json(), kube)


# ── pods ───────────────────────────────────────────────────────────────────────────


def test_borrar_pod_de_wine_api(client: TestClient, kube: FakeKube) -> None:
    body = client.delete(f"/monitor/pods/{POD_A}").json()

    assert body["deleted"] == POD_A
    assert kube.calls == [("GET", f"{PODS}/{POD_A}"), ("DELETE", f"{PODS}/{POD_A}")]
    assert kubectl_of(body) == [
        f"kubectl -n wine-mlops get pod {POD_A} --show-labels",
        f"kubectl -n wine-mlops delete pod {POD_A}",
    ]
    assert body["trace"][1]["verb"] == "DELETE"
    assert body["trace"][1]["path"] == f"/api/v1/namespaces/wine-mlops/pods/{POD_A}"
    assert_trace_matches(body, kube)


def test_no_borra_un_pod_que_no_es_de_wine_api(client: TestClient, kube: FakeKube) -> None:
    kube.routes[("GET", f"{PODS}/wine-monitor-abc")] = pod("wine-monitor-abc", app="wine-monitor")
    response = client.delete("/monitor/pods/wine-monitor-abc")
    body = response.json()

    assert response.status_code == 403
    assert "no pertenece a wine-api" in body["detail"]
    assert kube.calls == [("GET", f"{PODS}/wine-monitor-abc")]
    assert_trace_matches(body, kube)


def test_borrar_pod_inexistente_404_con_traza(client: TestClient, kube: FakeKube) -> None:
    response = client.delete("/monitor/pods/wine-api-ya-no-existe")
    body = response.json()

    assert response.status_code == 404
    assert "not found" in body["detail"]
    assert body["trace"][0]["status"] == 404 and "not found" in body["trace"][0]["error"]
    assert_trace_matches(body, kube)


def test_borrar_pod_nombre_invalido_400(client: TestClient, kube: FakeKube) -> None:
    response = client.delete("/monitor/pods/Nombre_Malo")
    assert response.status_code == 400
    assert kube.calls == []


# ── HPA y escalado ─────────────────────────────────────────────────────────────────


def test_escalar_con_hpa_activo_409(client: TestClient, kube: FakeKube) -> None:
    response = client.put("/monitor/scale", json={"replicas": 3})
    body = response.json()

    assert response.status_code == 409
    assert "HPA está activo" in body["detail"]
    assert kube.calls == [("GET", HPA)]
    assert_trace_matches(body, kube)


def test_escalar_sin_hpa(client: TestClient, kube: FakeKube) -> None:
    del kube.routes[("GET", HPA)]
    response = client.put("/monitor/scale", json={"replicas": 3})
    body = response.json()

    assert response.status_code == 200 and body["replicas"] == 3
    assert kube.calls == [("GET", HPA), ("PATCH", f"{DEPLOYMENT}/scale")]
    assert kubectl_of(body)[1] == "kubectl -n wine-mlops scale deployment wine-api --replicas=3"
    assert [t["status"] for t in body["trace"]] == [404, 200]
    assert kube.requests[1]["body"] == {"spec": {"replicas": 3}}
    assert kube.requests[1]["content_type"] == "application/merge-patch+json"
    assert_trace_matches(body, kube)


@pytest.mark.parametrize("replicas", [1, 4, 50])
def test_escalar_fuera_de_rango_422(client: TestClient, kube: FakeKube, replicas: int) -> None:
    response = client.put("/monitor/scale", json={"replicas": replicas})
    assert response.status_code == 422
    assert "entre 2 y 3" in response.json()["detail"]
    assert kube.calls == []


def test_maximo_manual_configurable(client: TestClient, kube: FakeKube, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_MANUAL_REPLICAS", "4")
    del kube.routes[("GET", HPA)]
    assert client.put("/monitor/scale", json={"replicas": 4}).status_code == 200


def test_apagar_hpa(client: TestClient, kube: FakeKube) -> None:
    body = client.put("/monitor/hpa", json={"enabled": False}).json()

    assert body["enabled"] is False and body["changed"] is True
    assert kube.calls == [("DELETE", HPA)]
    assert kubectl_of(body) == ["kubectl -n wine-mlops delete hpa wine-api"]
    assert_trace_matches(body, kube)


def test_encender_hpa_aplica_el_manifiesto(client: TestClient, kube: FakeKube) -> None:
    body = client.put("/monitor/hpa", json={"enabled": True}).json()

    assert body["enabled"] is True and body["changed"] is True
    assert kube.calls == [("POST", HPAS)]
    assert kubectl_of(body) == ["kubectl apply -f k8s/hpa/hpa.yaml"]
    sent = kube.requests[0]["body"]
    assert sent["kind"] == "HorizontalPodAutoscaler"
    assert (sent["spec"]["minReplicas"], sent["spec"]["maxReplicas"]) == (2, 3)
    assert_trace_matches(body, kube)


def test_encender_hpa_que_ya_existe_no_es_error(client: TestClient, kube: FakeKube) -> None:
    kube.routes[("POST", HPAS)] = KubeError(409, "already exists")
    response = client.put("/monitor/hpa", json={"enabled": True})
    body = response.json()

    assert response.status_code == 200 and body["changed"] is False
    assert body["trace"][0]["status"] == 409
