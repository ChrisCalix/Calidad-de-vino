#!/usr/bin/env bash
# Deja la API desplegada en el Kubernetes de Docker Desktop, con metrics-server y HPA,
# más wine-monitor y la interfaz web (http://localhost:8081).
# Idempotente: se puede ejecutar con el namespace borrado o con todo ya desplegado.
#
#   scripts/k8s_up.sh
#
# Requisitos: MLflow arriba (docker compose up -d mlflow) con el alias champion y la
# imagen wine-api:local construida (docker compose build api).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib_k8s.sh"

paso() { echo; info "── $* ──"; }

paso "1/9 Comprobaciones previas"
exigir_contexto
exigir_mlflow

# El nodo guarda en caché cada etiqueta que descarga: si wine-api:local se reconstruye,
# con IfNotPresent seguiría usando la copia vieja. Por eso se despliega una etiqueta
# única derivada del ID de la imagen; imagen nueva => etiqueta nueva => rollout.
if ! ID_IMAGEN="$(docker image inspect wine-api:local --format '{{.Id}}' 2>/dev/null)"; then
  error "no existe la imagen wine-api:local. Constrúyela con: docker compose build api"
  exit 1
fi
ID_CORTO="${ID_IMAGEN#sha256:}"
IMAGEN="wine-api:local-${ID_CORTO:0:12}"
docker tag wine-api:local "$IMAGEN"
info "imagen a desplegar: $IMAGEN"

paso "2/9 metrics-server"
# kubectl apply -f k8s/ no es recursivo: cada carpeta se aplica de forma explícita.
kc apply -f "$ROOT/k8s/metrics-server/"
kc -n kube-system rollout status deployment/metrics-server --timeout=180s

paso "3/9 Namespace y configuración"
if [ "$(kc get ns "$NS" -o jsonpath='{.status.phase}' 2>/dev/null || true)" = "Terminating" ]; then
  info "el namespace $NS se está borrando; espero a que termine"
  kc wait --for=delete "namespace/$NS" --timeout=180s
fi
kc apply -f "$ROOT/k8s/base/namespace.yaml"
kc apply -f "$ROOT/k8s/base/configmap.yaml"

paso "4/9 Deployment y Service"
# Si el Deployment ya existe se conserva su número de réplicas vivo: puede haberlo
# fijado el HPA, y reaplicar "replicas: 2" pisaría su decisión.
REPLICAS=2
if k get deploy "$APP" >/dev/null 2>&1; then
  REPLICAS="$(deseadas)"
  info "el Deployment ya existe con $REPLICAS réplicas deseadas; se conservan"
fi
MANIFIESTO="$(sed -e "s|image: wine-api:local\$|image: $IMAGEN|" \
  -e "s|^  replicas: 2\$|  replicas: $REPLICAS|" "$ROOT/k8s/base/deployment.yaml")"
if ! echo "$MANIFIESTO" | grep -q "image: $IMAGEN\$" \
  || ! echo "$MANIFIESTO" | grep -q "^  replicas: $REPLICAS\$"; then
  error "no se pudo preparar deployment.yaml (¿cambió la línea image: o replicas:?)"
  exit 1
fi
echo "$MANIFIESTO" | kc apply -f -
kc apply -f "$ROOT/k8s/base/service.yaml"

paso "5/9 Rollout (cada pod descarga el modelo de MLflow antes de quedar Ready)"
if ! k rollout status "deployment/$APP" --timeout=300s; then
  error "el rollout no terminó en 300 s. Estado de los pods:"
  k get pods -l "app=$APP" -o wide
  k logs "deployment/$APP" --tail=5 || true
  exit 1
fi

paso "6/9 HPA y métricas"
kc apply -f "$HPA_MANIFIESTO"
info "espero a que kubectl top devuelva valores para los pods de la API"
inicio=$SECONDS
until [ "$(kc top pods -n "$NS" -l "app=$APP" --no-headers 2>/dev/null | wc -l | tr -d ' ')" -ge "$(listas)" ] \
  && [ "$(listas)" -ge 1 ]; do
  if [ $((SECONDS - inicio)) -ge 180 ]; then
    error "kubectl top pods sigue sin valores tras 180 s. Revisa metrics-server:"
    kc -n kube-system get pods -l k8s-app=metrics-server
    kc -n kube-system logs deployment/metrics-server --tail=10 || true
    exit 1
  fi
  sleep 5
done
kc top pods -n "$NS" -l "app=$APP"
info "espero a que el HPA lea la CPU (deja de mostrar <unknown>)"
inicio=$SECONDS
until [ -n "$(cpu_hpa)" ]; do
  if [ $((SECONDS - inicio)) -ge 120 ]; then
    error "el HPA sigue en <unknown> tras 120 s:"
    k describe hpa "$APP" | sed -n '/Conditions/,$p'
    exit 1
  fi
  sleep 5
done

paso "7/9 wine-monitor (estado y acciones del clúster para la UI)"
docker build -q -f "$ROOT/monitor/Dockerfile" -t wine-monitor:local "$ROOT" >/dev/null
IMAGEN_MONITOR="$(etiqueta_unica wine-monitor:local)"
info "imagen a desplegar: $IMAGEN_MONITOR"
# El Job de carga que lanza el monitor monta load.py desde este ConfigMap. El monitor no
# tiene permiso para crear ConfigMaps, así que se deja listo aquí.
k create configmap wine-load-script --from-file=load.py="$ROOT/k8s/load/load.py" \
  --dry-run=client -o yaml | k apply -f - >/dev/null
kc apply -f "$ROOT/k8s/monitor/rbac.yaml"
kc apply -f "$ROOT/k8s/monitor/service.yaml"
sed "s|image: wine-monitor:local\$|image: $IMAGEN_MONITOR|" "$ROOT/k8s/monitor/deployment.yaml" | kc apply -f -
k rollout status deployment/wine-monitor --timeout=120s

paso "8/9 Interfaz web"
docker build -q -t wine-ui:local "$ROOT/ui" >/dev/null
IMAGEN_UI="$(etiqueta_unica wine-ui:local)"
info "imagen a desplegar: $IMAGEN_UI"
kc apply -f "$ROOT/k8s/ui/service.yaml"
sed "s|image: wine-ui:local\$|image: $IMAGEN_UI|" "$ROOT/k8s/ui/deployment.yaml" | kc apply -f -
k rollout status deployment/wine-ui --timeout=120s

paso "9/9 Acceso desde el host"
inicio=$SECONDS
until [ "$(curl -s -m 3 -o /dev/null -w '%{http_code}' "$API_URL/ready" || true)" = "200" ]; do
  if [ $((SECONDS - inicio)) -ge 120 ]; then
    error "$API_URL/ready no responde 200 tras 120 s. Service:"
    k get svc "$APP"
    exit 1
  fi
  sleep 3
done

# La UI responde y llega, a través de nginx, a la API y al monitor del clúster.
for ruta in /healthz /api/model-info /monitor/status; do
  inicio=$SECONDS
  until [ "$(curl -s -m 3 -o /dev/null -w '%{http_code}' "$UI_URL$ruta" || true)" = "200" ]; do
    if [ $((SECONDS - inicio)) -ge 60 ]; then
      error "$UI_URL$ruta no responde 200 tras 60 s."
      k get pods -l 'app in (wine-ui, wine-monitor)'
      exit 1
    fi
    sleep 3
  done
done

echo
info "── Resumen ──"
k get all
echo
echo "\$ curl -s $API_URL/model-info"
curl -s -m 5 "$API_URL/model-info"
echo
echo
echo "Interfaz web:          $UI_URL"
echo "API desde el host:     $API_URL"
echo "API desde otros pods:  http://$APP.$NS.svc.cluster.local:8080"
echo "RESULTADO: OK"
