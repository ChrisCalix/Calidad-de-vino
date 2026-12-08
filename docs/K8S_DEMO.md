# Guion de demo: Kubernetes, autorreparación y autoescalado

Orden exacto para mostrar en vivo la API en el Kubernetes de Docker Desktop. Los tiempos
son los medidos en las corridas guardadas en `docs/evidence/04_*.txt`.

## Antes de empezar (5 minutos antes, no delante del público)

```bash
docker compose up -d mlflow          # MLflow en http://localhost:5678
docker compose build api             # solo si cambió el código de la API
scripts/k8s_up.sh                    # debe terminar con RESULTADO: OK
```

`k8s_up.sh` es idempotente: se puede repetir las veces que haga falta, con el namespace
borrado o con todo ya desplegado. Comprueba el contexto `docker-desktop`, que MLflow
responde y que existe `champion`; instala metrics-server; aplica namespace, ConfigMap,
Deployment, Service y HPA; y espera a que `kubectl top pods` y el HPA tengan valores.
Desde un namespace borrado tardó 45 s (`04_a_k8s_up.txt`).

Cierra lo que no se use en Docker Desktop: la memoria es el recurso escaso (ver
"Por qué maxReplicas = 3").

## Orden de la demostración

| # | Comando | Qué muestra | Duración medida | HPA |
| --- | --- | --- | --- | --- |
| 1 | `kubectl -n wine-mlops get all` y `curl -s localhost:8080/model-info` | 2 pods, Service LoadBalancer, versión servida | segundos | activo |
| 2 | `scripts/demo_k8s.sh balanceo` | 20 peticiones, 2 valores de `served_by` | ~2 s | no lo toca |
| 3 | `scripts/demo_k8s.sh autorreparacion` | borra un pod bajo tráfico; 0 peticiones fallidas | ~30 s | no lo toca |
| 4 | `scripts/demo_k8s.sh escalado` | 2 → 4 → 2 con `kubectl scale` | ~40 s | lo **retira** al empezar y lo **repone** al terminar |
| 5 | `scripts/demo_hpa.sh` | carga, subida a 3 réplicas y vuelta a 2 | ~4 min 15 s | activo |
| 6 | `kubectl -n wine-mlops describe hpa wine-api` | eventos `SuccessfulRescale` de subida y de bajada | segundos | activo |

Cada script termina con `RESULTADO: OK` o `RESULTADO: FALLA` y guarda su salida en
`docs/evidence/04_<modo>.txt`.

Reglas del orden:

- **El paso 4 es el único que retira el HPA**, y lo dice en pantalla. Mientras existe un
  HPA, cualquier `kubectl scale` dura unos segundos: el HPA lo deshace. Por eso el script
  lo borra, hace 2 → 4 → 2 y lo repone desde `k8s/hpa/hpa.yaml`, aunque se interrumpa con
  Ctrl+C.
- Tras el paso 4 el HPA recién creado muestra `cpu: <unknown>` durante 15 a 30 s. Es
  normal: `demo_hpa.sh` espera hasta 90 s a que lea la CPU antes de lanzar la carga.
- `demo_hpa.sh` exige empezar con 2 pods Ready. Si se acaba de lanzar carga a mano, hay
  que esperar a que el HPA vuelva a 2 (`kubectl -n wine-mlops get hpa wine-api -w`).
- No hace falta reaplicar manifiestos entre pasos. Si se quiere, se usa `scripts/k8s_up.sh`
  y no `kubectl apply -f k8s/base/deployment.yaml`: ese archivo dice `replicas: 2` y
  aplicarlo a mano pisaría lo que el HPA haya decidido. `k8s_up.sh` conserva el valor vivo.

## Qué pasa en `demo_hpa.sh` y cuánto tarda cada fase

| Fase | Qué se ve | Tiempo |
| --- | --- | --- |
| Comprobaciones previas | metrics-server, MLflow, 2 pods Ready, HPA sin `<unknown>`, memoria | 5 a 20 s (hasta 90 s si el HPA es nuevo) |
| Carga | Job `wine-load-xxxxx` dentro del clúster: 8 hilos contra `/predict` durante 150 s | 150 s |
| Subida | la CPU pasa del 60 % y el HPA pide 3 réplicas | a los ~30 s de empezar la carga; el pod nuevo queda Ready ~15 s después |
| Bajada | termina la carga, la CPU cae, pasa la ventana de 60 s y sale 1 pod | 75 a 135 s tras terminar la carga |

La bajada es más lenta que la subida **a propósito**: la ventana de estabilización de
60 s exige que la recomendación de bajar se mantenga, y después se retira 1 pod cada 30 s.
El script lo anuncia en pantalla y espera hasta 10 minutos antes de dar la bajada por
fallida.

Parámetros: `scripts/demo_hpa.sh [duración_s] [hilos]`. La carga es un Job creado con
`generateName` y `kubectl create`, así que cada corrida genera carga de verdad; usa la
imagen que el Deployment tiene en ese momento. Para lanzar solo la carga:
`scripts/k8s_load.sh 150 8`.

## Por qué maxReplicas = 3

En Docker Desktop los nodos de Kubernetes y los contenedores de `docker compose`
comparten la memoria de **una sola máquina virtual**. El planificador no ve ese límite:
cada nodo anuncia como `allocatable` casi toda la VM.

Medido en esta máquina con 2 réplicas en marcha (`04_hpa.txt`, comprobaciones previas):

| Concepto | Memoria |
| --- | --- |
| VM de Docker Desktop (`docker info`) | 3.918 Mi |
| Nodos de Kubernetes (`kubectl top nodes`) | − 1.544 Mi |
| Otros contenedores: MLflow (`docker stats`) | − 1.582 Mi |
| **Libre real** | **792 Mi** |

Cada réplica tiene un límite de 512 Mi (usa unos 220 Mi en reposo y hasta 280 Mi recién
arrancada) y el pod de carga, 128 Mi:

- `maxReplicas: 3` → 1 réplica nueva × 512 Mi + 128 Mi = **640 Mi ≤ 792 Mi**: cabe.
- `maxReplicas: 4` → 2 × 512 Mi + 128 Mi = 1.152 Mi > 792 Mi: no cabe.

El planificador habría aceptado más (3.156 Mi libres según los requests), y ese es el
problema: la primera versión del HPA tenía `maxReplicas: 5` y al arrancar la cuarta y la
quinta réplica la VM se quedó sin memoria. Las sondas de todos los pods empezaron a
agotar el tiempo, liveness reinició contenedores sanos, el pod de carga murió por
`OOMKilled` y hasta `kube-scheduler` y `coredns` entraron en `CrashLoopBackOff`. Desde
fuera parecía que "el HPA no escalaba ni bajaba".

`demo_hpa.sh` repite este cálculo antes de cada corrida y no lanza la carga si no hay
memoria. Para escalar más hay que subir la memoria de Docker Desktop (Settings >
Resources) o reducir lo que ocupa MLflow, y entonces subir `maxReplicas`.

El paso 4 (`escalado`) llega a 4 réplicas durante unos segundos, sin carga: por uso real
cabe (2 réplicas nuevas × ~280 Mi), pero es el punto de más memoria de toda la demo.

## Si algo falla en vivo

**El HPA muestra `cpu: <unknown>`**

1. Si el HPA tiene menos de 30 s (recién creado o repuesto por `escalado`), esperar.
2. `kubectl top pods -n wine-mlops`: si da error, metrics-server no está listo.
   `kubectl -n kube-system get pods -l k8s-app=metrics-server` y sus logs.
3. `scripts/k8s_up.sh` lo reinstala y espera a que haya métricas. `kubectl apply -f k8s/`
   no sirve: no es recursivo y no aplica `k8s/metrics-server/`.
4. `kubectl -n wine-mlops describe hpa wine-api`: la condición `ScalingActive` dice el
   motivo exacto (por ejemplo, un contenedor sin request de CPU).

**Un pod queda `Pending`**

- `kubectl -n wine-mlops describe pod <pod>`: un evento `FailedScheduling` con
  `Insufficient memory` o `Insufficient cpu` significa que no cabe en el nodo.
  `demo_hpa.sh` lo detecta y lo explica en pantalla.
- Solución: liberar memoria (cerrar contenedores) o bajar `maxReplicas`.

**Un pod queda `Running` pero `0/1` (no llega a Ready)**

- Casi siempre es MLflow: el pod no puede descargar el modelo.
  `curl -s localhost:8080/ready` o `kubectl -n wine-mlops logs <pod>` muestran el motivo;
  `demo_hpa.sh` lo imprime si el pod lleva más de 60 s sin estar Ready.
- `curl -f http://localhost:5678/health`; si falla, `docker compose up -d mlflow`. El pod
  reintenta solo cada 5 s: no hay que reiniciarlo.

**Varios pods se reinician a la vez o todo va muy lento**

- Es falta de memoria en la VM de Docker (ver la sección anterior).
  `docker stats --no-stream` y `kubectl top nodes` lo confirman.
- `kubectl -n wine-mlops delete job -l app=wine-load` detiene la carga; después esperar a
  que el HPA vuelva a 2.

**Las réplicas no suben durante la carga**

- `kubectl -n wine-mlops logs -l app=wine-load`: debe verse el ritmo de peticiones. Con
  unos pocos `curl` a mano o desde la UI no se alcanza el 60 % de CPU; hace falta el Job.
- `kubectl top pods -n wine-mlops`: cada pod debe pasar de 150m (60 % de 250m).

**`scripts/demo_hpa.sh` sale en las comprobaciones previas**

- El mensaje dice qué falta y cómo corregirlo. Lo habitual: no hay 2 pods Ready porque
  una prueba anterior todavía está bajando.

**Empezar de cero**

```bash
kubectl delete namespace wine-mlops
scripts/k8s_up.sh
```

## Para la UI (Dev A)

Desde otros pods del clúster la API está en
`http://wine-api.wine-mlops.svc.cluster.local:8080` (Service `wine-api`, puerto 8080).
Desde el navegador o el host: `http://localhost:8080`.

La interfaz (etapa 5) ya consume ese Service desde dentro del clúster: su guion está en
[UI_DEMO.md](UI_DEMO.md).
