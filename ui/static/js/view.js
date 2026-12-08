// Vista: todo lo que toca el DOM de las tres pestañas y de la barra superior.
// No hace peticiones ni guarda estado: recibe datos del controlador y los pinta.

import { $, esc } from './dom.js';
import {
  FEATURES, LABELS, RANGES, explainCondition, formatAge, formatClock, formatDuration, hpaGuide, indicator,
} from './model.js';
import { kubectlPreview } from './monitorClient.js';

const show = (node, visible) => node.classList.toggle('d-none', !visible);

// ── barra superior y avisos ────────────────────────────────────────────────────────

export function renderBar(model) {
  const { status, modelInfo, apiError, monitorError } = model;
  $('#bar-model').textContent = modelInfo
    ? `v${modelInfo.model_version} @${modelInfo.model_alias ?? 'sin alias'}`
    : (apiError ? 'API sin respuesta' : '…');
  const d = status?.deployment;
  $('#bar-pods').textContent = monitorError ? '—' : (d ? `${d.ready} / ${d.desired}` : '…');
  const hpa = status?.hpa;
  let cpu = '…';
  if (monitorError) cpu = '—';
  else if (hpa && !hpa.exists) cpu = 'HPA apagado';
  else if (hpa) cpu = `${hpa.current_cpu_percent ?? '<unknown>'}${hpa.current_cpu_percent == null ? '' : ' %'} / ${hpa.target_cpu_percent} %`;
  $('#bar-cpu').textContent = cpu;

  const state = indicator(status, monitorError);
  $('#bar-dot').className = `dot dot-${state.color}`;
  $('#bar-text').textContent = state.text;
  $('#bar-state').title = monitorError || (status?.avisos || []).map((a) => a.message).join('\n') || 'Sin avisos';
}

const ALERT_CLASS = { error: 'danger', warn: 'warning', info: 'info' };

function avisosHtml(avisos) {
  return avisos.map((a) => `<div class="alert alert-${ALERT_CLASS[a.level] || 'warning'} py-2 mb-2"><strong>Aviso:</strong> ${esc(a.message)}</div>`).join('');
}

export function renderAvisos(model) {
  const { status, monitorError, apiError } = model;
  const global = [];
  if (apiError && apiError.kind !== 'validation') global.push({ level: 'error', message: apiError.message });
  $('#avisos').innerHTML = avisosHtml(global);
  for (const banner of document.querySelectorAll('.monitor-down')) {
    show(banner, Boolean(monitorError));
    banner.textContent = monitorError
      ? `wine-monitor no responde: no se puede leer el estado del clúster ni ejecutar acciones. La pestaña Predicción sigue funcionando. (${monitorError})`
      : '';
  }
  $('#hpa-avisos').innerHTML = monitorError ? '' : avisosHtml(status?.avisos || []);
}

// ── predicción ─────────────────────────────────────────────────────────────────────

export function renderFields() {
  $('#predict-fields').innerHTML = FEATURES.map((name) => `
    <div class="col-sm-6 col-xl-4">
      <label class="form-label small mb-0" for="f-${name}">${esc(LABELS[name])}</label>
      <input class="form-control form-control-sm" id="f-${name}" name="${name}" inputmode="decimal"
             autocomplete="off" placeholder="${RANGES[name][0]} – ${RANGES[name][1]}">
      <div class="invalid-feedback"></div>
    </div>`).join('');
}

export function fillForm(record) {
  for (const name of FEATURES) $(`#f-${name}`).value = record[name];
  showFieldErrors({});
}

export function readForm() {
  return Object.fromEntries(FEATURES.map((name) => [name, $(`#f-${name}`).value]));
}

export function showFieldErrors(errors) {
  for (const name of FEATURES) {
    const input = $(`#f-${name}`);
    input.classList.toggle('is-invalid', Boolean(errors[name]));
    input.nextElementSibling.textContent = errors[name] || '';
  }
}

export function renderPredictLoading(loading) {
  const button = $('#predict-submit');
  button.disabled = loading;
  button.innerHTML = loading ? '<span class="spinner-border spinner-border-sm"></span> Prediciendo…' : 'Predecir';
}

export function renderPredictResult(result) {
  const prediction = result.predictions[0];
  const premium = prediction.premium === 1;
  const percent = (prediction.probability_premium * 100).toFixed(1);
  $('#predict-result').innerHTML = `
    <div class="result-class ${premium ? 'result-premium' : 'text-secondary'}">${premium ? '★ Premium' : 'No premium'}</div>
    <div class="mb-1">Probabilidad de premium: <strong>${percent} %</strong></div>
    <div class="progress mb-3" style="height:.6rem"><div class="progress-bar" style="width:${percent}%;background:var(--wine)"></div></div>
    <dl class="row result-meta mb-0">
      <dt class="col-4">Versión</dt><dd class="col-8">${esc(result.model_version)}</dd>
      <dt class="col-4">Alias</dt><dd class="col-8">${esc(result.model_alias ?? 'sin alias')}</dd>
      <dt class="col-4">run_id</dt><dd class="col-8">${esc(result.run_id)}</dd>
      <dt class="col-4">served_by</dt><dd class="col-8">${esc(result.served_by)}</dd>
      <dt class="col-4">Latencia</dt><dd class="col-8">${result.ms} ms</dd>
    </dl>`;
}

const ERROR_TITLES = {
  network: 'Sin conexión con la API',
  down: 'API caída',
  no_model: 'API sin modelo cargado',
  validation: 'Datos rechazados por la API',
  http: 'Error de la API',
};

export function renderPredictError(error) {
  const hint = {
    down: 'Comprueba los pods en la pestaña Balanceador.',
    no_model: 'Los pods no pudieron descargar el modelo: comprueba que MLflow está arriba y que existe el alias champion.',
    network: 'Comprueba que la UI sigue desplegada en el clúster.',
  }[error.kind] || '';
  $('#predict-result').innerHTML = `<div class="alert alert-${error.kind === 'validation' ? 'warning' : 'danger'} mb-0">
    <strong>${esc(ERROR_TITLES[error.kind] || 'Error')}</strong><br>${esc(error.message)}${hint ? `<br><span class="small">${esc(hint)}</span>` : ''}</div>`;
}

// ── balanceador ────────────────────────────────────────────────────────────────────

const NEW_POD_SECONDS = 60;

export function renderPods(model) {
  const body = $('#pods-body');
  if (model.monitorError) {
    body.innerHTML = '<tr><td colspan="9" class="text-danger">Sin datos: wine-monitor no responde.</td></tr>';
    return;
  }
  const pods = model.status?.pods || [];
  if (!pods.length) {
    body.innerHTML = '<tr><td colspan="9" class="text-muted">No hay pods de wine-api.</td></tr>';
    return;
  }
  body.innerHTML = pods.map((pod) => {
    const isNew = !pod.terminating && (pod.age_seconds ?? 999) < NEW_POD_SECONDS;
    const rowClass = pod.terminating ? 'pod-terminating' : (!pod.ready ? 'pod-notready' : (isNew ? 'pod-new' : ''));
    const badge = pod.terminating
      ? '<span class="badge text-bg-danger">terminando</span>'
      : (isNew ? '<span class="badge text-bg-success">nuevo</span>' : '');
    const ready = pod.ready ? '<span class="text-success">✔ sí</span>' : '<span class="text-warning-emphasis">✖ no</span>';
    return `<tr class="${rowClass}">
      <td class="pod-name"><span class="pod-swatch" style="background:${model.colorOf(pod.name)}"></span>${esc(pod.name)} ${badge}</td>
      <td>${esc(pod.status)}</td><td>${ready}</td><td>${pod.restarts}</td><td>${formatAge(pod.age_seconds)}</td>
      <td>${pod.cpu_millicores == null ? '—' : `${pod.cpu_millicores}m`}</td>
      <td>${pod.memory_mi == null ? '—' : `${pod.memory_mi} Mi`}</td>
      <td class="small text-muted">${esc(pod.node ?? '—')}</td>
      <td class="text-end"><button class="btn btn-sm btn-outline-danger py-0" data-delete-pod="${esc(pod.name)}"
        title="${esc(kubectlPreview.deletePod(pod.name))}" ${pod.terminating ? 'disabled' : ''}>Eliminar</button></td>
    </tr>`;
  }).join('');
}

export function renderDistribution(summary, progress, chart, colorOf) {
  $('#dist-progress').textContent = progress;
  if (!summary) return;
  const verdict = $('#dist-verdict');
  show(verdict, true);
  verdict.className = `verdict ${summary.verdict.ok ? 'verdict-ok' : 'verdict-bad'}`;
  verdict.textContent = summary.verdict.text;
  chart.update(summary, colorOf);
  const rows = summary.pods.map((pod) => `<tr><td class="pod-name">${esc(pod)}</td><td>${summary.byPod[pod]}</td><td>${summary.share[pod].toFixed(1)} %</td></tr>`).join('');
  const codes = Object.entries(summary.byCode).map(([code, n]) => `${code === 'red' ? 'sin respuesta' : code}: ${n}`).join(' · ');
  $('#dist-stats').innerHTML = `
    <table class="table table-sm mb-1"><thead><tr><th>Pod</th><th>Peticiones</th><th>Porcentaje</th></tr></thead><tbody>${rows}</tbody></table>
    <div>Latencia media <strong>${summary.meanMs == null ? '—' : `${summary.meanMs.toFixed(0)} ms`}</strong> ·
    p95 <strong>${summary.p95Ms == null ? '—' : `${summary.p95Ms} ms`}</strong> ·
    errores <strong class="${summary.failed ? 'text-danger' : ''}">${summary.failed}</strong> de ${summary.total} · códigos ${esc(codes)}</div>`;
}

export function renderTraffic(model) {
  const { traffic } = model;
  $('#traffic-ok').textContent = traffic.ok;
  const fail = $('#traffic-fail');
  fail.textContent = traffic.failed;
  fail.classList.toggle('has-failures', traffic.failed > 0);
  $('#traffic-timeline').innerHTML = traffic.timeline.map((item) => (item.ok
    ? `<span style="background:${model.colorOf(item.pod)}" title="${formatClock(item.t)} · ${esc(item.pod)}"></span>`
    : `<span class="failed" title="${formatClock(item.t)} · fallida (${item.status || 'sin respuesta'})"></span>`)).join('');
  const pods = [...new Set(traffic.timeline.filter((i) => i.ok).map((i) => i.pod))].sort();
  $('#traffic-legend').innerHTML = pods.map((pod) => `<span class="me-3 pod-name"><span class="pod-swatch" style="background:${model.colorOf(pod)}"></span>${esc(pod)}</span>`).join('');
}

export function renderHeal(model, nowMs, failuresSince) {
  const node = $('#heal-result');
  const { active, last, error } = model.heal;
  if (error) {
    node.innerHTML = `<span class="text-danger fw-semibold">✖ ${esc(error)}</span>`;
  } else if (active) {
    node.innerHTML = `<span class="spinner-border spinner-border-sm text-warning"></span>
      Autorreparación en curso: se eliminó <code>${esc(active.deleted)}</code> hace ${formatDuration((nowMs - active.startedAt) / 1000)};
      esperando a que el reemplazo quede listo. Fallos de tráfico desde entonces: <strong>${failuresSince}</strong>.`;
  } else if (last) {
    const traffic = last.trafficRequests == null
      ? 'Sin tráfico continuo durante la prueba: actívalo para comprobar que no falla ninguna petición.'
      : `Durante la reposición se enviaron ${last.trafficRequests} peticiones y fallaron <strong>${last.trafficFailures}</strong>.`;
    node.innerHTML = `<span class="text-success fw-semibold">✔ Repuesto en ${last.seconds} s:</span>
      <code>${esc(last.replacement)}</code> sustituyó a <code>${esc(last.deleted)}</code>. ${traffic}`;
  }
}

// ── autoescalado ───────────────────────────────────────────────────────────────────

let loadDefaultsSet = false;

export function renderHpa(model, nowMs, busy) {
  const { status } = model;
  if (!status || model.monitorError) return;
  const { hpa, deployment, load, limits } = status;
  const on = hpa.exists;

  $('#hpa-cpu').textContent = on ? `${hpa.current_cpu_percent ?? '<unknown>'}${hpa.current_cpu_percent == null ? '' : ' %'} / ${hpa.target_cpu_percent} %` : 'HPA apagado';
  const bar = $('#hpa-cpu-bar');
  const ratio = on && hpa.current_cpu_percent != null ? hpa.current_cpu_percent / hpa.target_cpu_percent : 0;
  bar.style.width = `${Math.min(ratio * 100, 100)}%`;
  bar.className = `progress-bar ${ratio >= 1 ? 'bg-danger' : 'bg-success'}`;
  $('#hpa-replicas').textContent = `${deployment?.current ?? '—'} / ${on ? (hpa.desired_replicas ?? '—') : (deployment?.desired ?? '—')}`;
  $('#hpa-ready').textContent = deployment ? `${deployment.ready} listas · ${deployment.available} disponibles` : '';
  $('#hpa-range').textContent = on ? `${hpa.min_replicas} – ${hpa.max_replicas}` : '—';
  $('#hpa-last-scale').textContent = on && hpa.last_scale_time ? `último escalado ${formatClock(hpa.last_scale_time)}` : '';
  $('#hpa-conditions').innerHTML = on
    ? hpa.conditions.map(explainCondition).map((c) => `<li><span class="ctype ${c.ok ? 'text-success' : 'text-danger'}">${esc(c.type)}</span> — ${esc(c.text)}</li>`).join('')
    : '<li class="text-muted">El HPA no existe: nadie recalcula las réplicas.</li>';

  // Carga
  if (!loadDefaultsSet && limits?.load) {
    for (const [id, key] of [['load-duration', 'duration_seconds'], ['load-threads', 'threads'], ['load-parallelism', 'parallelism']]) {
      const input = $(`#${id}`);
      input.min = limits.load[key].min;
      input.max = limits.load[key].max;
      input.value = limits.load[key].default;
      input.title = `Entre ${limits.load[key].min} y ${limits.load[key].max}`;
    }
    loadDefaultsSet = true;
  }
  const start = $('#load-start');
  const stop = $('#load-stop');
  start.disabled = load.active || busy.load;
  stop.disabled = !load.active || busy.load;
  start.title = kubectlPreview.startLoad();
  stop.title = kubectlPreview.stopLoad(load.name);
  $('#load-countdown').innerHTML = load.active
    ? `<span class="spinner-grow spinner-grow-sm text-danger"></span> Carga en curso (<code>${esc(load.name)}</code>, ${load.threads} hilos × ${load.parallelism} pod): quedan <strong>${formatDuration(load.remaining_seconds)}</strong> de ${formatDuration(load.duration_seconds)}.`
    : '<span class="text-muted">Sin carga en curso.</span>';
  $('#hpa-guide').textContent = hpaGuide(status, nowMs, model.history.lastLoadEnd());

  // Escalado manual
  const toggle = $('#hpa-switch');
  if (!busy.hpa) toggle.checked = on;
  toggle.disabled = Boolean(busy.hpa);
  toggle.title = kubectlPreview.setHpa(!on);
  const select = $('#scale-select');
  const range = limits?.manual_replicas ?? { min: 2, max: 3 };
  if (select.options.length !== range.max - range.min + 1) {
    select.innerHTML = Array.from({ length: range.max - range.min + 1 }, (_, i) => `<option>${range.min + i}</option>`).join('');
    select.value = String(deployment?.desired ?? range.min);
  }
  select.disabled = on;
  const apply = $('#scale-apply');
  apply.disabled = on || Boolean(busy.scale);
  apply.title = on ? 'Apaga el HPA para escalar a mano' : kubectlPreview.scale(select.value);
}

export function renderActionError(selector, message) {
  const node = $(selector);
  show(node, Boolean(message));
  node.textContent = message || '';
}

export function renderEvents(model) {
  const body = $('#events-body');
  if (!model.events.length) {
    body.innerHTML = '<tr><td colspan="4" class="text-muted">Sin eventos recientes (Kubernetes los conserva 1 hora).</td></tr>';
    return;
  }
  body.innerHTML = model.events.map((event) => `<tr class="${event.type === 'Warning' ? 'table-warning' : ''}">
    <td class="text-nowrap">${event.time ? formatClock(event.time) : '—'}</td>
    <td><strong>${esc(event.reason)}</strong></td>
    <td class="pod-name">${esc(event.kind === 'HorizontalPodAutoscaler' ? 'hpa' : event.kind.toLowerCase())}/${esc(event.object)}</td>
    <td>${esc(event.message)}</td></tr>`).join('');
}

export function renderCycle(model) {
  const node = $('#cycle-verdict');
  const { current, last } = model.cycle;
  if (current) {
    show(node, true);
    node.className = 'verdict mt-3 bg-light text-secondary';
    node.textContent = `Ciclo en curso desde las ${formatClock(current.startedAt)}: empezó con ${current.from} réplicas, pico ${current.peak}.`;
  } else if (last) {
    show(node, true);
    node.className = `verdict mt-3 ${last.ok ? 'verdict-ok' : 'verdict-bad'}`;
    node.innerHTML = `${last.ok ? '✔' : '✖'} ${esc(last.text)}
      <button class="btn btn-sm btn-outline-dark ms-2 py-0" id="cycle-download">Descargar registro (JSON)</button>`;
  }
}

// ── confirmación ───────────────────────────────────────────────────────────────────

/** Abre el diálogo y resuelve true si se confirma. */
export function confirmAction({ title, text, kubectl, okLabel }) {
  $('#confirm-title').textContent = title;
  $('#confirm-text').textContent = text;
  $('#confirm-kubectl').textContent = kubectl;
  $('#confirm-ok').textContent = okLabel;
  const element = $('#confirm-modal');
  const modal = window.bootstrap.Modal.getOrCreateInstance(element);
  return new Promise((resolve) => {
    let confirmed = false;
    const onOk = () => { confirmed = true; modal.hide(); };
    const onHidden = () => {
      $('#confirm-ok').removeEventListener('click', onOk);
      element.removeEventListener('hidden.bs.modal', onHidden);
      resolve(confirmed);
    };
    $('#confirm-ok').addEventListener('click', onOk);
    element.addEventListener('hidden.bs.modal', onHidden);
    modal.show();
  });
}
