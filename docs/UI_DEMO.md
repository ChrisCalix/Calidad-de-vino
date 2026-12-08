# Guion de demo: la interfaz web dentro del clúster

Todo lo que muestra la interfaz sale de Kubernetes: las predicciones vienen del Service
`wine-api` y el estado de pods y del HPA, de la API de Kubernetes a través de
`wine-monitor`. Los tiempos y cifras de este guion son los medidos en
[evidence/05_ui_verificacion.txt](evidence/05_ui_verificacion.txt).

## Antes de empezar

```bash
docker compose up -d mlflow          # el alias champion ya asignado (etapa 2)
docker compose build api             # solo si cambió el código de la API
scripts/k8s_up.sh                    # termina con RESULTADO: OK
docker compose stop api              # la API de compose NO hace falta: se apaga a propósito
```

Abrir <http://localhost:8081>. La barra superior debe mostrar el modelo (`v2 @champion`),
`Pods 2 / 2`, la CPU frente al objetivo y el indicador en verde.

## Arquitectura en una imagen

```
navegador ──► Service wine-ui :8081 (LoadBalancer) ──► nginx (2 pods)
                                                         ├─ /         estáticos
                                                         ├─ /api/     ──► Service wine-api :8080 ──► pods wine-api (2–3)
                                                         └─ /monitor/ ──► Service wine-monitor :8000 (ClusterIP)
                                                                              └─► API de Kubernetes (ServiceAccount wine-monitor)
```

## Orden de la demostración

| # | Pestaña | Qué se hace | Qué se ve | Duración medida |
| --- | --- | --- | --- | --- |
| 1 | Predicción | «Ejemplo tinto» → «Predecir» | Clase, probabilidad, versión, alias, `run_id` y `served_by` | segundos |
| 2 | Balanceador | 100 peticiones, concurrencia 5 → «Enviar» | Barras por pod y «Balanceo OK: 2 pods distintos atendieron» | ~2 s |
| 3 | Balanceador | Activar «Tráfico continuo» y «Eliminar» en un pod | El pod pasa a *terminando*, aparece uno *nuevo*, fallidas = 0 | ~23 s |
| 4 | Autoescalado | «Iniciar carga» (150 s, 8 hilos, 1 pod) | CPU por encima del objetivo, réplicas 2 → 3 y vuelta a 2 | ~4 min |
| 5 | Autoescalado | Apagar «HPA activo», escalar a 4 y a 2, encenderlo | Escalado manual sin que el HPA lo deshaga | ~1 min |
| 6 | Consola | Desplegar cualquier acción | HTTP → llamadas a Kubernetes → `kubectl` equivalente | — |

Consejos:

- Desactiva el tráfico continuo antes del paso 4: 5 peticiones por segundo ya suponen
  cerca de un 20 % de CPU por pod y adelantarían el escalado.
- Tras el paso 3 espera a que la CPU baje (el pod nuevo gasta CPU al arrancar y descargar
  el modelo) antes de iniciar la carga.
- Tras encender el HPA en el paso 5 la CPU aparece unos segundos como `<unknown>` y la
  barra se pone en ámbar con su aviso: es lo esperado, no una falla.

## Qué botón ejecuta qué

Al pasar el cursor por cada botón aparece el comando antes de pulsarlo; después de pulsar,
la consola muestra lo que realmente se ejecutó, con los nombres reales.

| Botón | Petición del navegador | Llamada a la API de Kubernetes | `kubectl` equivalente |
| --- | --- | --- | --- |
| Predecir / Enviar / Tráfico continuo | `POST /api/predict` | ninguna (nginx → Service → pod) | — |
| (sondeo cada 3 s) | `GET /monitor/status` | 5 lecturas: deployment, pods, métricas, HPA, jobs | `kubectl -n wine-mlops get deployment wine-api`, `get pods -l app=wine-api`, `top pods -l app=wine-api`, `get hpa wine-api`, `get jobs -l app=wine-load` |
| (sondeo cada 9 s) | `GET /monitor/events` | `GET /api/v1/namespaces/wine-mlops/events` | `kubectl -n wine-mlops get events --sort-by=.lastTimestamp` |
| Eliminar (pod) | `DELETE /monitor/pods/<pod>` | `GET` y `DELETE /api/v1/namespaces/wine-mlops/pods/<pod>` | `kubectl -n wine-mlops delete pod <pod>` |
| Iniciar carga | `POST /monitor/load` | `POST /apis/batch/v1/namespaces/wine-mlops/jobs` | `kubectl -n wine-mlops create -f k8s/load/job.yaml` |
| Detener carga | `DELETE /monitor/load` | `DELETE /apis/batch/v1/namespaces/wine-mlops/jobs/<job>` | `kubectl -n wine-mlops delete job <job>` |
| HPA activo (apagar) | `PUT /monitor/hpa {"enabled":false}` | `DELETE …/horizontalpodautoscalers/wine-api` | `kubectl -n wine-mlops delete hpa wine-api` |
| HPA activo (encender) | `PUT /monitor/hpa {"enabled":true}` | `POST …/horizontalpodautoscalers` | `kubectl apply -f k8s/hpa/hpa.yaml` |
| Escalar | `PUT /monitor/scale {"replicas":n}` | `PATCH …/deployments/wine-api/scale` | `kubectl -n wine-mlops scale deployment wine-api --replicas=<n>` |

El Job de carga es el de la etapa 4 ([k8s/load/job.yaml](../k8s/load/job.yaml)): el monitor
sustituye sus marcadores (imagen del Deployment, duración, hilos) igual que
`scripts/k8s_load.sh`, y lo crea con `generateName`.

## Cómo se demuestra que la UI consume el clúster

1. `docker compose stop api` y `pgrep -fl uvicorn` vacío: no queda ninguna API local, y
   `curl http://localhost:8000/health` no responde.
2. La pestaña Predicción sigue funcionando y `served_by` es el nombre de un pod.
3. `curl -s http://localhost:8081/api/model-info` y `…/monitor/status` responden a través
   del nginx de la UI.
4. Los nombres que pinta la tabla de pods son los de `kubectl -n wine-mlops get pods`.

## Si algo falla en vivo

| Síntoma | Causa habitual | Qué hacer |
| --- | --- | --- |
| Indicador rojo «Monitor sin respuesta» | El pod `wine-monitor` no está listo | `kubectl -n wine-mlops get pods -l app=wine-monitor`; Predicción sigue funcionando |
| Aviso «metrics-server no responde» | `metrics-server` caído | `kubectl -n kube-system rollout status deploy/metrics-server` |
| Aviso «CPU en `<unknown>`» | HPA recién creado o sin métricas | Esperar 15–30 s |
| Aviso «pod … lleva N s sin quedar listo» | MLflow no responde | `docker compose up -d mlflow` |
| «API sin modelo cargado (503)» | Lo mismo: los pods no descargaron el modelo | Igual que la fila anterior |
| «Ya hay una carga en curso» (409) | Se pulsó «Iniciar carga» dos veces | Esperar o «Detener carga» |
| Sin gráficas | El navegador no llega al CDN de Chart.js | El resto de la interfaz funciona; revisar la red |
| No abre `localhost:8081` | La UI no está desplegada | `scripts/k8s_up.sh` |

## Evidencia de la etapa

- [evidence/05_ui_verificacion.txt](evidence/05_ui_verificacion.txt): salida real de la
  lista de verificación a–h.
- `evidence/05_ui_ciclo_hpa_1.json` y `05_ui_ciclo_hpa_2.json`: registro de cada ciclo de
  autoescalado, tal como lo descarga el botón «Descargar registro (JSON)».
- `evidence/05_ui_consola.json`: la sesión de la consola (botón «Descargar»).
- Capturas `05_ui_balanceo.png`, `05_ui_autorreparacion.png`, `05_ui_autoescalado.png` y
  `05_ui_consola.png`: las toma la persona que presenta.
