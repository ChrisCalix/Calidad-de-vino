#!/usr/bin/env bash
# Demostraciones de Kubernetes sobre la API desplegada con scripts/k8s_up.sh.
#
#   scripts/demo_k8s.sh balanceo         20 peticiones repartidas entre pods
#   scripts/demo_k8s.sh autorreparacion  borra un pod bajo tráfico; 0 peticiones fallidas
#   scripts/demo_k8s.sh escalado         2 -> 4 -> 2 con kubectl scale
#
# Cada modo guarda docs/evidence/04_<modo>.txt (o el archivo de la variable EVIDENCIA)
# y termina con RESULTADO: OK o RESULTADO: FALLA.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib_k8s.sh"

EJEMPLO="$ROOT/docs/examples/red_wine.json"

encabezado() {
  echo "# scripts/demo_k8s.sh $1"
  echo "# $(date '+%Y-%m-%d %H:%M:%S %z')"
  echo
}

previas() {
  exigir_contexto || return 1
  if ! k get deploy "$APP" >/dev/null 2>&1; then
    error "no existe el Deployment $APP en $NS. Ejecuta antes: scripts/k8s_up.sh"
    return 1
  fi
  if [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$API_URL/ready" || true)" != "200" ]; then
    error "$API_URL/ready no responde 200. Ejecuta antes: scripts/k8s_up.sh"
    return 1
  fi
}

# ── balanceo ────────────────────────────────────────────────────────────────────
balanceo() {
  encabezado balanceo
  previas || { echo "RESULTADO: FALLA"; return 1; }
  local total=20 i cuerpo pod salida distintos
  salida="$(mktemp)"
  info "$total peticiones a $API_URL/model-info, una conexión nueva por petición"
  for i in $(seq 1 "$total"); do
    # Cada curl es un proceso y una conexión TCP nuevos: no hay keep-alive que fije un pod.
    cuerpo="$(curl -s -m 5 -H 'Connection: close' "$API_URL/model-info" || true)"
    pod="$(echo "$cuerpo" | sed -n 's/.*"served_by":"\([^"]*\)".*/\1/p')"
    printf '  %2d  served_by=%s\n' "$i" "${pod:-SIN_RESPUESTA}"
    echo "${pod:-SIN_RESPUESTA}" >>"$salida"
  done
  echo
  echo "Peticiones por pod:"
  sort "$salida" | uniq -c
  echo
  echo "\$ kubectl -n $NS get pods -l app=$APP -o wide"
  k get pods -l "app=$APP" -o wide
  distintos="$(grep -v SIN_RESPUESTA "$salida" | sort -u | wc -l | tr -d ' ')"
  local sin
  sin="$(grep -c SIN_RESPUESTA "$salida" || true)"
  rm -f "$salida"
  echo
  echo "Valores distintos de served_by: $distintos (criterio: >= 2). Sin respuesta: $sin (criterio: 0)."
  if [ "$distintos" -ge 2 ] && [ "$sin" -eq 0 ]; then
    echo "RESULTADO: OK"
  else
    echo "RESULTADO: FALLA"
    return 1
  fi
}

# ── autorreparación ─────────────────────────────────────────────────────────────
# Peticiones continuas a /predict hasta que desaparezca el archivo bandera.
bucle_peticiones() {
  local registro="$1" bandera="$2" codigo
  while [ -f "$bandera" ]; do
    codigo="$(curl -s -o /dev/null -m 5 -w '%{http_code}' -H 'Content-Type: application/json' \
      -H 'Connection: close' -d @"$EJEMPLO" "$API_URL/predict" || true)"
    echo "$(hora) ${codigo:-000}" >>"$registro"
    sleep 0.1
  done
}

autorreparacion() {
  encabezado autorreparacion
  previas || { echo "RESULTADO: FALLA"; return 1; }
  local registro bandera bucle victima inicio recuperado=0 d l existe total fallidas
  registro="$(mktemp)"
  bandera="$(mktemp)"

  if hay_hpa; then
    info "hay un HPA activo: las réplicas deseadas pueden cambiar durante la prueba"
    k get hpa "$APP"
  else
    info "no hay HPA: las réplicas deseadas las fija el Deployment"
  fi
  echo "\$ kubectl -n $NS get pods -l app=$APP"
  k get pods -l "app=$APP"
  echo

  bucle_peticiones "$registro" "$bandera" &
  bucle=$!
  # Si el script se interrumpe, el bucle de fondo no queda huérfano.
  trap 'rm -f "$bandera"; kill "$bucle" 2>/dev/null' EXIT
  info "bucle de peticiones a $API_URL/predict en marcha; 5 s de tráfico antes de borrar"
  sleep 5

  victima="$(k get pods -l "app=$APP" --field-selector=status.phase=Running \
    -o jsonpath='{range .items[?(@.status.containerStatuses[0].ready==true)]}{.metadata.name}{"\n"}{end}' | head -1)"
  if [ -z "$victima" ]; then
    error "no hay ningún pod Ready que borrar"
    rm -f "$bandera"; wait "$bucle" 2>/dev/null
    echo "RESULTADO: FALLA"
    return 1
  fi
  info "borro el pod $victima (réplicas deseadas ahora: $(deseadas))"
  k delete pod "$victima" --wait=false

  # Se espera a que los pods Ready igualen lo que el Deployment desea EN ESE MOMENTO
  # (el HPA puede cambiarlo), y a que el pod borrado haya desaparecido del todo.
  inicio=$SECONDS
  while [ $((SECONDS - inicio)) -lt 240 ]; do
    d="$(deseadas)"
    l="$(listas)"
    existe=si
    k get pod "$victima" >/dev/null 2>&1 || existe=no
    printf '  [%s] deseadas=%s ready=%s  pod borrado sigue existiendo=%s\n' "$(hora)" "$d" "$l" "$existe"
    if [ "$l" = "$d" ] && [ "$existe" = no ]; then
      recuperado=1
      break
    fi
    sleep 2
  done
  info "5 s más de tráfico tras la recuperación"
  sleep 5
  rm -f "$bandera"
  wait "$bucle" 2>/dev/null
  trap - EXIT

  echo
  echo "\$ kubectl -n $NS get pods -l app=$APP"
  k get pods -l "app=$APP"
  echo
  total="$(wc -l <"$registro" | tr -d ' ')"
  fallidas="$(awk '$2 != "200"' "$registro" | wc -l | tr -d ' ')"
  if [ "$fallidas" -gt 0 ]; then
    echo "Peticiones fallidas (hora y código HTTP; 000 = sin respuesta):"
    awk '$2 != "200"' "$registro" | head -20
  fi
  rm -f "$registro"
  echo "Tiempo hasta recuperar las réplicas deseadas: $((SECONDS - inicio - 5)) s"
  echo "Peticiones totales: $total. Fallidas: $fallidas (criterio: 0)."
  if [ "$recuperado" -eq 1 ] && [ "$fallidas" -eq 0 ] && [ "$total" -gt 0 ]; then
    echo "RESULTADO: OK"
  else
    [ "$recuperado" -eq 1 ] || echo "Los pods Ready no volvieron al valor deseado en 240 s."
    echo "RESULTADO: FALLA"
    return 1
  fi
}

# ── escalado manual ─────────────────────────────────────────────────────────────
HPA_RETIRADO=0

reponer_hpa() {
  if [ "$HPA_RETIRADO" -eq 1 ]; then
    info "repongo el HPA desde k8s/hpa/hpa.yaml"
    kc apply -f "$HPA_MANIFIESTO" && HPA_RETIRADO=0
  fi
}

escalar_a() {
  local objetivo="$1"
  echo
  echo "\$ kubectl -n $NS scale deployment/$APP --replicas=$objetivo"
  k scale "deployment/$APP" --replicas="$objetivo"
  if esperar_replicas "$objetivo" 240; then
    k get pods -l "app=$APP"
    info "$objetivo réplicas Ready"
  else
    error "no se llegó a $objetivo réplicas Ready en 240 s"
    k get pods -l "app=$APP"
    return 1
  fi
}

escalado() {
  encabezado escalado
  previas || { echo "RESULTADO: FALLA"; return 1; }
  local iniciales ok=1
  iniciales="$(deseadas)"
  info "réplicas deseadas al empezar: $iniciales"

  if hay_hpa; then
    if [ ! -f "$HPA_MANIFIESTO" ]; then
      error "hay un HPA en el clúster pero falta $HPA_MANIFIESTO para reponerlo; no lo toco"
      echo "RESULTADO: FALLA"
      return 1
    fi
    echo
    echo "AVISO: hay un HPA activo. Mientras exista deshace cualquier kubectl scale, así que"
    echo "       lo RETIRO durante esta prueba y lo REPONGO al terminar."
    k get hpa "$APP"
    k delete hpa "$APP" --wait=true
    HPA_RETIRADO=1
    # Pase lo que pase (error, Ctrl+C), el HPA vuelve a quedar puesto.
    trap reponer_hpa EXIT
  else
    info "no hay HPA: nada que retirar"
  fi

  escalar_a 2 || ok=0
  [ "$ok" -eq 1 ] && { escalar_a 4 || ok=0; }
  [ "$ok" -eq 1 ] && { escalar_a 2 || ok=0; }

  echo
  if [ "$HPA_RETIRADO" -eq 1 ]; then
    reponer_hpa
    trap - EXIT
    info "el HPA vuelve a gobernar las réplicas (tarda unos segundos en leer la CPU)"
    k get hpa "$APP"
  elif [ "$(deseadas)" != "$iniciales" ]; then
    info "dejo el Deployment con las $iniciales réplicas que tenía al empezar"
    k scale "deployment/$APP" --replicas="$iniciales"
    esperar_replicas "$iniciales" 240 || ok=0
  fi

  echo
  echo "Secuencia pedida: 2 -> 4 -> 2. Réplicas deseadas al terminar: $(deseadas), Ready: $(listas)."
  if [ "$ok" -eq 1 ]; then
    echo "RESULTADO: OK"
  else
    echo "RESULTADO: FALLA"
    return 1
  fi
}

MODO="${1:-}"
case "$MODO" in
  balanceo | autorreparacion | escalado)
    con_evidencia "${EVIDENCIA:-$ROOT/docs/evidence/04_$MODO.txt}" "$MODO"
    ;;
  *)
    echo "Uso: scripts/demo_k8s.sh [balanceo|autorreparacion|escalado]"
    exit 2
    ;;
esac
