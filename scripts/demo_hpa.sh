#!/usr/bin/env bash
# Demostración del autoescalado: genera carga, muestra cómo el HPA sube las réplicas y
# espera a que vuelvan al mínimo.
#
#   scripts/demo_hpa.sh [duracion_carga_segundos] [hilos]      (por defecto 150 y 8)
#
# Guarda docs/evidence/04_hpa.txt (o el archivo de la variable EVIDENCIA) y termina con
# RESULTADO: OK solo si las réplicas subieron por encima del mínimo y volvieron a él.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib_k8s.sh"

DURACION="${1:-150}"
HILOS="${2:-8}"
ESPERA_BAJADA=600
# Límite de memoria del pod de carga (k8s/load/job.yaml).
MEM_CARGA_MI=128
INTERVALO=5

# ── comprobaciones previas: mensaje claro y salida inmediata ────────────────────
previas() {
  info "── Comprobaciones previas ──"
  exigir_contexto || return 1

  if ! kc top pods -n "$NS" -l "app=$APP" --no-headers >/dev/null 2>&1; then
    error "metrics-server no devuelve métricas (kubectl top pods falla)."
    echo "       Sin métricas el HPA queda en cpu: <unknown> y nunca escala."
    echo "       Corrige con: scripts/k8s_up.sh"
    return 1
  fi
  info "metrics-server devuelve métricas"

  exigir_mlflow || return 1

  if ! hay_hpa; then
    error "no existe el HPA $APP en $NS. Corrige con: scripts/k8s_up.sh"
    return 1
  fi
  MIN="$(k get hpa "$APP" -o jsonpath='{.spec.minReplicas}')"
  MAX="$(k get hpa "$APP" -o jsonpath='{.spec.maxReplicas}')"
  OBJETIVO="$(k get hpa "$APP" -o jsonpath='{.spec.metrics[0].resource.target.averageUtilization}')"

  local d l t
  d="$(deseadas)"; l="$(listas)"; t="$(pods_totales)"
  if [ "$d" != "$MIN" ] || [ "$l" != "$MIN" ] || [ "$t" != "$MIN" ]; then
    error "se esperaban $MIN pods Ready y hay: deseadas=$d ready=$l pods=$t."
    echo "       Si acaba de terminar otra prueba, espera a que el HPA vuelva al mínimo:"
    echo "       kubectl -n $NS get hpa $APP -w"
    k get pods -l "app=$APP"
    return 1
  fi
  info "$MIN pods Ready (mínimo del HPA)"

  local inicio=$SECONDS cpu=""
  while [ $((SECONDS - inicio)) -lt 90 ]; do
    cpu="$(cpu_hpa)"
    [ -n "$cpu" ] && break
    sleep 5
  done
  if [ -z "$cpu" ]; then
    error "el HPA sigue en cpu: <unknown> tras 90 s. Condiciones del HPA:"
    k describe hpa "$APP" | sed -n '/Conditions/,$p'
    echo "       Causas habituales: metrics-server no listo o pods sin requests de CPU."
    return 1
  fi
  info "el HPA lee la CPU: ${cpu}% (objetivo ${OBJETIVO}%)"

  # Memoria para llegar al máximo: (max - min) x límite de memoria por pod, más el
  # límite del pod de carga.
  local limite limite_mi necesaria
  limite="$(k get deploy "$APP" -o jsonpath='{.spec.template.spec.containers[0].resources.limits.memory}')"
  limite_mi="$(a_mi "$limite")"
  necesaria=$(((MAX - MIN) * limite_mi + MEM_CARGA_MI))
  memoria_libre
  if [ "$LIBRE_MI" -lt "$necesaria" ]; then
    error "memoria insuficiente para llegar a $MAX réplicas: hacen falta ${necesaria}Mi"
    echo "       ($((MAX - MIN)) pods x $limite + ${MEM_CARGA_MI}Mi del pod de carga) y hay ${LIBRE_MI}Mi libres."
    echo "       $LIBRE_DETALLE"
    echo "       Con menos memoria los pods quedan Pending o la VM de Docker se queda sin"
    echo "       memoria y fallan las sondas. Sube la memoria de Docker Desktop (Settings >"
    echo "       Resources), para otros contenedores o baja maxReplicas en k8s/hpa/hpa.yaml."
    return 1
  fi
  info "memoria suficiente: hacen falta ${necesaria}Mi y hay ${LIBRE_MI}Mi libres"
  echo "           $LIBRE_DETALLE"
}

# ── seguimiento ─────────────────────────────────────────────────────────────────
# Explica, una sola vez por pod, los que están Pending o tardan en quedar Ready.
explicar_pods() {
  local pod estado motivo edad
  while read -r pod estado edad; do
    [ -n "$pod" ] || continue
    grep -q "^$pod\$" "$EXPLICADOS" && continue
    if [ "$estado" = "Pending" ]; then
      motivo="$(k get events --field-selector "involvedObject.name=$pod,reason=FailedScheduling" \
        -o jsonpath='{.items[-1:].message}' 2>/dev/null || true)"
      [ -n "$motivo" ] || continue
      echo "    ! $pod está Pending: $motivo"
      echo "      (sin sitio en el nodo: falta memoria o CPU para sus requests)"
      echo "$pod" >>"$EXPLICADOS"
    elif [ "$edad" -ge 60 ]; then
      motivo="$(k logs "$pod" --tail=40 2>/dev/null | grep 'No se pudo cargar el modelo' | tail -1 || true)"
      echo "    ! $pod lleva ${edad}s sin quedar Ready (estado $estado)."
      if [ -n "$motivo" ]; then
        echo "      La API dice: $motivo"
        echo "      (el pod no puede descargar el modelo: revisa MLflow en $MLFLOW_URL)"
      else
        k get events --field-selector "involvedObject.name=$pod" \
          -o jsonpath='{range .items[-2:]}      {.reason}: {.message}{"\n"}{end}' 2>/dev/null || true
      fi
      echo "$pod" >>"$EXPLICADOS"
    fi
  done <<EOF
$(k get pods -l "app=$APP" -o jsonpath='{range .items[?(@.status.containerStatuses[0].ready!=true)]}{.metadata.name}{" "}{.status.phase}{" "}{.metadata.creationTimestamp}{"\n"}{end}' 2>/dev/null |
    while read -r p f creado; do
      [ -n "$p" ] || continue
      echo "$p $f $(($(date -u +%s) - $(date -u -j -f '%Y-%m-%dT%H:%M:%SZ' "$creado" +%s 2>/dev/null || date -u -d "$creado" +%s)))"
    done)
EOF
}

# Una línea de estado. Deja en ACTUALES, DESEADAS_HPA y READY los valores leídos.
linea_estado() {
  local cpu
  cpu="$(cpu_hpa)"
  ACTUALES="$(k get hpa "$APP" -o jsonpath='{.status.currentReplicas}' 2>/dev/null || true)"
  DESEADAS_HPA="$(k get hpa "$APP" -o jsonpath='{.status.desiredReplicas}' 2>/dev/null || true)"
  READY="$(listas)"
  printf '  %s  cpu=%4s%% / %s%%   actuales=%s  deseadas=%s  ready=%s   %s\n' \
    "$(hora)" "${cpu:-?}" "$OBJETIVO" "${ACTUALES:-?}" "${DESEADAS_HPA:-?}" "$READY" "$1"
  explicar_pods
}

demo() {
  echo "# scripts/demo_hpa.sh $DURACION $HILOS"
  echo "# $(date '+%Y-%m-%d %H:%M:%S %z')"
  echo
  previas || { echo "RESULTADO: FALLA (comprobaciones previas)"; return 1; }

  EXPLICADOS="$(mktemp)"
  local job fin maximo="$MIN" inicio subio=0 bajo=0

  echo
  info "── Subida: carga de $DURACION s con $HILOS hilos ──"
  if ! job="$("$ROOT/scripts/k8s_load.sh" "$DURACION" "$HILOS")"; then
    error "no se pudo crear el Job de carga"
    echo "RESULTADO: FALLA"
    return 1
  fi
  info "Job de carga creado: $job (imagen $(k get "$job" -o jsonpath='{.spec.template.spec.containers[0].image}'))"
  echo "  El HPA puede subir como mucho $(k get hpa "$APP" -o jsonpath='{.spec.behavior.scaleUp.policies[0].value}') pods cada $(k get hpa "$APP" -o jsonpath='{.spec.behavior.scaleUp.policies[0].periodSeconds}') s, hasta $MAX réplicas."
  echo "  La primera subida tarda de 30 a 60 s: metrics-server mide cada 15 s y el HPA decide cada 15 s."
  echo

  inicio=$SECONDS
  while :; do
    fin="$(k get "$job" -o jsonpath='{.status.succeeded}{.status.failed}' 2>/dev/null || true)"
    linea_estado "carga en curso ($((SECONDS - inicio)) s)"
    [ "${ACTUALES:-0}" -gt "$maximo" ] 2>/dev/null && maximo="$ACTUALES"
    [ -n "$fin" ] && break
    if [ $((SECONDS - inicio)) -gt $((DURACION + 120)) ]; then
      error "el Job de carga no terminó en $((DURACION + 120)) s"
      k describe "$job" | tail -15
      break
    fi
    sleep "$INTERVALO"
  done
  echo
  echo "\$ kubectl -n $NS logs $job"
  k logs "$job" 2>&1 | sed 's/^/  /'
  echo
  if [ "$maximo" -gt "$MIN" ]; then
    subio=1
    info "SUBIDA: el HPA llegó a $maximo réplicas (mínimo $MIN, máximo $MAX)"
  else
    error "SUBIDA: las réplicas no pasaron de $MIN durante la carga"
    k describe hpa "$APP" | sed -n '/Conditions/,$p'
    kc top pods -n "$NS" -l "app=$APP" || true
  fi

  # Tiempo de bajada esperado según el behavior del HPA.
  local ventana paso periodo pasos estimado ahora
  ventana="$(k get hpa "$APP" -o jsonpath='{.spec.behavior.scaleDown.stabilizationWindowSeconds}')"
  paso="$(k get hpa "$APP" -o jsonpath='{.spec.behavior.scaleDown.policies[0].value}')"
  periodo="$(k get hpa "$APP" -o jsonpath='{.spec.behavior.scaleDown.policies[0].periodSeconds}')"
  ahora="$(deseadas)"
  pasos=$(((ahora - MIN + paso - 1) / paso))
  [ "$pasos" -lt 1 ] && pasos=1
  estimado=$((45 + ventana + (pasos - 1) * periodo + 30))
  echo
  info "── Bajada: de $ahora a $MIN réplicas ──"
  echo "  La bajada es lenta A PROPÓSITO; no es que el HPA no reduzca:"
  echo "   - ~45 s hasta que la CPU medida refleja que la carga terminó;"
  echo "   - ${ventana} s de ventana de estabilización (la recomendación debe mantenerse);"
  echo "   - después baja $paso pod cada $periodo s: $pasos pasos de $ahora a $MIN;"
  echo "   - cada pod que sale tarda unos segundos más en terminar (preStop)."
  echo "  Tiempo esperado: unos $estimado s. Se espera como máximo $ESPERA_BAJADA s."
  echo

  inicio=$SECONDS
  while [ $((SECONDS - inicio)) -lt "$ESPERA_BAJADA" ]; do
    linea_estado "bajando ($((SECONDS - inicio)) s)"
    if [ "$(deseadas)" = "$MIN" ] && [ "$READY" = "$MIN" ] && [ "$(pods_totales)" = "$MIN" ]; then
      bajo=1
      break
    fi
    sleep "$INTERVALO"
  done
  echo
  if [ "$bajo" -eq 1 ]; then
    info "BAJADA: de vuelta en $MIN réplicas tras $((SECONDS - inicio)) s (estimado: $estimado s)"
  else
    error "BAJADA: no se volvió a $MIN réplicas en $ESPERA_BAJADA s"
    k describe hpa "$APP" | sed -n '/Conditions/,$p'
  fi
  rm -f "$EXPLICADOS"

  echo
  echo "\$ kubectl -n $NS describe hpa $APP   (eventos)"
  k describe hpa "$APP" | sed -n '/^Events:/,$p'
  echo
  echo "\$ kubectl -n $NS get pods -l app=$APP"
  k get pods -l "app=$APP"
  echo
  echo "Mínimo $MIN, máximo alcanzado $maximo, réplicas al terminar $(deseadas)."
  if [ "$subio" -eq 1 ] && [ "$bajo" -eq 1 ]; then
    echo "RESULTADO: OK"
  else
    echo "RESULTADO: FALLA"
    return 1
  fi
}

case "$DURACION$HILOS" in
  *[!0-9]*) echo "Uso: scripts/demo_hpa.sh [duracion_carga_segundos] [hilos]"; exit 2 ;;
esac
con_evidencia "${EVIDENCIA:-$ROOT/docs/evidence/04_hpa.txt}" demo
