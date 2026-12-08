#!/usr/bin/env bash
# Funciones compartidas por k8s_up.sh, k8s_load.sh, demo_k8s.sh y demo_hpa.sh.
# Se carga con `source`; no hace nada por sí solo. Compatible con el bash 3.2 de macOS.

NS="wine-mlops"
APP="wine-api"
CONTEXTO="docker-desktop"
MODELO="wine-premium-classifier"
API_URL="${API_URL:-http://localhost:8080}"
MLFLOW_URL="${MLFLOW_URL:-http://localhost:5678}"
UI_URL="${UI_URL:-http://localhost:8081}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HPA_MANIFIESTO="$ROOT/k8s/hpa/hpa.yaml"

# kubectl siempre contra el contexto de Docker Desktop, pase lo que pase con el actual.
kc() { kubectl --context "$CONTEXTO" "$@"; }
k() { kc -n "$NS" "$@"; }

hora() { date '+%H:%M:%S'; }
info() { echo "[$(hora)] $*"; }
error() { echo "[$(hora)] ERROR: $*"; }

exigir_contexto() {
  local actual
  actual="$(kubectl config current-context 2>/dev/null || true)"
  if [ "$actual" != "$CONTEXTO" ]; then
    error "el contexto de kubectl es '${actual:-ninguno}' y debe ser '$CONTEXTO'."
    echo "       Corrige con: kubectl config use-context $CONTEXTO"
    return 1
  fi
  if ! kc get nodes >/dev/null 2>&1; then
    error "el clúster no responde. ¿Está activado Kubernetes en Docker Desktop?"
    return 1
  fi
  info "contexto de kubectl: $actual"
}

# MLflow responde y el alias champion existe. Deja la versión en CHAMPION_VERSION.
exigir_mlflow() {
  local codigo respuesta
  codigo="$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$MLFLOW_URL/health" || true)"
  if [ "$codigo" != "200" ]; then
    error "MLflow no responde en $MLFLOW_URL/health (HTTP ${codigo:-000})."
    echo "       Sin MLflow los pods nuevos no pueden descargar el modelo y nunca quedan Ready."
    echo "       Levántalo con: docker compose up -d mlflow"
    return 1
  fi
  respuesta="$(curl -s -m 5 \
    "$MLFLOW_URL/api/2.0/mlflow/registered-models/alias?name=$MODELO&alias=champion" || true)"
  CHAMPION_VERSION="$(echo "$respuesta" | grep -o '"version": *"[0-9]*"' | head -1 | grep -o '[0-9][0-9]*' || true)"
  if [ -z "$CHAMPION_VERSION" ]; then
    error "el modelo '$MODELO' no tiene el alias champion en $MLFLOW_URL."
    echo "       Regístralo con: make register"
    return 1
  fi
  info "MLflow sano; champion = versión $CHAMPION_VERSION de $MODELO"
}

# Etiqueta única derivada del ID de la imagen $1 (p. ej. wine-ui:local -> wine-ui:local-<id>).
# El nodo guarda en caché cada etiqueta: con IfNotPresent nunca vería un :local reconstruido.
etiqueta_unica() {
  local id
  id="$(docker image inspect "$1" --format '{{.Id}}')" || return 1
  id="${id#sha256:}"
  docker tag "$1" "$1-${id:0:12}"
  echo "$1-${id:0:12}"
}

# Réplicas que el Deployment quiere en este momento (las fije una persona o el HPA).
deseadas() { k get deploy "$APP" -o jsonpath='{.spec.replicas}' 2>/dev/null; }

# Réplicas Ready en este momento.
listas() {
  local n
  n="$(k get deploy "$APP" -o jsonpath='{.status.readyReplicas}' 2>/dev/null || true)"
  echo "${n:-0}"
}

# Pods de la API que existen, incluidos los que están terminando.
pods_totales() { k get pods -l "app=$APP" --no-headers 2>/dev/null | wc -l | tr -d ' '; }

hay_hpa() { k get hpa "$APP" >/dev/null 2>&1; }

# Uso de CPU que ve el HPA, en % del request. Vacío si todavía es <unknown>.
cpu_hpa() {
  k get hpa "$APP" \
    -o jsonpath='{.status.currentMetrics[0].resource.current.averageUtilization}' 2>/dev/null || true
}

# Espera a que el Deployment quiera $1 réplicas, las tenga Ready y no queden pods de más.
esperar_replicas() {
  local objetivo="$1" limite="${2:-180}" inicio=$SECONDS
  while [ $((SECONDS - inicio)) -lt "$limite" ]; do
    if [ "$(deseadas)" = "$objetivo" ] && [ "$(listas)" = "$objetivo" ] \
      && [ "$(pods_totales)" = "$objetivo" ]; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# Convierte una cantidad de memoria de Kubernetes (Ki, Mi, Gi, bytes...) a Mi enteros.
a_mi() {
  awk -v q="$1" 'BEGIN {
    n = q; sub(/[A-Za-z]+$/, "", n); u = q; sub(/^[0-9.]+/, "", u)
    if (u == "Ki") m = n / 1024
    else if (u == "Mi") m = n
    else if (u == "Gi") m = n * 1024
    else if (u == "k") m = n * 1000 / 1048576
    else if (u == "M") m = n * 1000000 / 1048576
    else if (u == "G") m = n * 1000000000 / 1048576
    else if (u == "") m = n / 1048576
    else m = 0
    printf "%d", m
  }'
}

# Memoria disponible para pods nuevos, en Mi. Deja el resultado en LIBRE_MI y el
# detalle en LIBRE_DETALLE. Toma el menor de dos límites:
#  - planificador: allocatable menos requests, en los nodos sin taint NoSchedule;
#  - real: en Docker Desktop los nodos kind y los contenedores de docker compose (MLflow)
#    comparten la memoria de UNA máquina virtual. Al total de la VM (docker info) se le
#    resta el uso real de los nodos (kubectl top nodes) y de los demás contenedores
#    (docker stats). El planificador no ve este límite: si se supera, la VM entera se
#    queda sin memoria y fallan las sondas de todos los pods.
memoria_libre() {
  local nodo alloc efectos alloc_mi req req_mi suma libre_plan=0 nodos_mi=0 otros_mi=0 uso vm_mi
  while IFS="$(printf '\t')" read -r nodo alloc efectos; do
    [ -n "$nodo" ] || continue
    case "$efectos" in *NoSchedule*) continue ;; esac
    alloc_mi="$(a_mi "$alloc")"
    suma=0
    for req in $(kc get pods -A --field-selector "spec.nodeName=$nodo" \
      -o jsonpath='{range .items[?(@.status.phase!="Succeeded")]}{range .spec.containers[*]}{.resources.requests.memory}{" "}{end}{end}'); do
      req_mi="$(a_mi "$req")"
      suma=$((suma + req_mi))
    done
    libre_plan=$((libre_plan + alloc_mi - suma))
  done <<NODOS
$(kc get nodes -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.status.allocatable.memory}{"\t"}{.spec.taints[*].effect}{"\n"}{end}')
NODOS
  for uso in $(kc top nodes --no-headers 2>/dev/null | awk '{print $4}'); do
    nodos_mi=$((nodos_mi + $(a_mi "$uso")))
  done
  # docker stats da "1.5GiB / 3.8GiB": se toma el primer valor y se quita la B final.
  for uso in $(docker stats --no-stream --format '{{.MemUsage}}' 2>/dev/null | awk '{sub(/B$/, "", $1); print $1}'); do
    otros_mi=$((otros_mi + $(a_mi "$uso")))
  done
  vm_mi="$(a_mi "$(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0)")"
  local libre_real=$((vm_mi - nodos_mi - otros_mi))
  LIBRE_MI="$libre_plan"
  [ "$libre_real" -lt "$LIBRE_MI" ] && LIBRE_MI="$libre_real"
  LIBRE_DETALLE="real ${libre_real}Mi = VM ${vm_mi}Mi - nodos ${nodos_mi}Mi - otros contenedores ${otros_mi}Mi; planificador ${libre_plan}Mi"
}

# Guarda en el archivo $1 todo lo que imprima la función $2 (con sus argumentos) y
# sale con el código de esa función.
con_evidencia() {
  local archivo="$1"
  shift
  mkdir -p "$(dirname "$archivo")"
  "$@" 2>&1 | tee "$archivo"
  local codigo="${PIPESTATUS[0]}"
  echo "(evidencia guardada en ${archivo#"$ROOT"/})"
  return "$codigo"
}
