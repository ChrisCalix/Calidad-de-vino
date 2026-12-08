#!/usr/bin/env bash
# Lanza un Job de carga contra la API dentro del clúster y escribe su nombre.
#
#   scripts/k8s_load.sh [duracion_segundos] [hilos]      (por defecto 150 y 8)
#
# Cada ejecución crea un Job nuevo (generateName + kubectl create), con la misma imagen
# que el Deployment tiene en ese momento. Ver el progreso: kubectl -n wine-mlops logs -f <job>
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib_k8s.sh"

DURACION="${1:-150}"
HILOS="${2:-8}"
case "$DURACION$HILOS" in
  *[!0-9]*) error "duración e hilos deben ser enteros positivos"; exit 1 ;;
esac

IMAGEN="$(k get deploy "$APP" -o jsonpath='{.spec.template.spec.containers[0].image}')"

# El script de carga viaja en un ConfigMap; apply lo actualiza si load.py cambió.
k create configmap wine-load-script --from-file=load.py="$ROOT/k8s/load/load.py" \
  --dry-run=client -o yaml | k apply -f - >/dev/null

sed -e "s|__IMAGEN__|$IMAGEN|" \
  -e "s|__DURACION__|$DURACION|" \
  -e "s|__HILOS__|$HILOS|" \
  -e "s|__LIMITE__|$((DURACION + 90))|" \
  "$ROOT/k8s/load/job.yaml" | k create -f - -o name
