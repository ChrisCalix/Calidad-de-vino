// Controlador: une eventos de la página, adaptadores (apiClient, monitorClient), modelo y vista.

import { createApiClient } from './apiClient.js';
import { createDistributionChart, createHpaChart } from './charts.js';
import { createConsoleView } from './consoleView.js';
import { $, downloadJson } from './dom.js';
import { AppModel, EXAMPLES, formatClock, summarizeBatch, validateRecord } from './model.js';
import { createMonitorClient, kubectlPreview } from './monitorClient.js';
import * as view from './view.js';

const POLL_SECONDS = 3;
const EVENTS_EVERY_TICKS = 3;
const TRAFFIC_INTERVAL_MS = 200;
// El tráfico continuo no apila peticiones: si ya hay estas en vuelo, se salta el turno.
// Sin este tope, un pod lento recibiría cada vez más peticiones a la vez hasta caerse.
const TRAFFIC_MAX_IN_FLIGHT = 2;
const TRAFFIC_TIMEOUT_MS = 3000;

const model = new AppModel();
const onTrace = (event) => model.console.add(event);
// Los dos adaptadores son el único camino hacia la red, y los dos publican en la consola.
const api = createApiClient({ onTrace, origin: window.location.origin });
const monitor = createMonitorClient({ onTrace, origin: window.location.origin });

const busy = { load: false, hpa: false, scale: false };
let distChart;
let hpaChart;
let healBaseline = null;

const exportSession = () => model.console.export({
  origin: window.location.origin,
  model_info: model.modelInfo,
  last_status: model.status,
});

function renderCluster() {
  const now = Date.now();
  view.renderBar(model);
  view.renderAvisos(model);
  view.renderPods(model);
  view.renderHpa(model, now, busy);
  view.renderCycle(model);
  view.renderHeal(model, now, healBaseline ? model.traffic.failed - healBaseline.failed : 0);
  hpaChart.update(model.history);
}

// ── sondeo periódico ───────────────────────────────────────────────────────────────

let tick = 0;
let polling = false;

async function pollStatus() {
  try {
    const status = await monitor.status({ poll: 'monitor-status', intervalSeconds: POLL_SECONDS });
    const { healed } = model.setStatus(status);
    if (healed && healBaseline) {
      healed.trafficRequests = healBaseline.running ? (model.traffic.ok + model.traffic.failed) - healBaseline.total : null;
      healed.trafficFailures = model.traffic.failed - healBaseline.failed;
      healBaseline = null;
    }
  } catch (error) {
    model.setMonitorError(error.message);
  }
}

async function pollModelInfo() {
  try {
    model.modelInfo = await api.modelInfo({ poll: 'api-model-info', intervalSeconds: POLL_SECONDS });
    model.apiError = null;
  } catch (error) {
    model.modelInfo = null;
    model.apiError = error;
  }
}

async function pollEvents() {
  try {
    const data = await monitor.events({ poll: 'monitor-events', intervalSeconds: POLL_SECONDS * EVENTS_EVERY_TICKS });
    model.events = data.events;
    view.renderEvents(model);
  } catch {
    // El aviso de monitor caído ya lo da el sondeo de estado.
  }
}

async function poll() {
  if (polling) return;
  polling = true;
  try {
    const jobs = [pollStatus(), pollModelInfo()];
    if (tick % EVENTS_EVERY_TICKS === 0) jobs.push(pollEvents());
    tick += 1;
    await Promise.all(jobs);
    renderCluster();
  } finally {
    polling = false;
  }
}

// ── predicción ─────────────────────────────────────────────────────────────────────

async function onPredict(event) {
  event.preventDefault();
  const checked = validateRecord(view.readForm());
  view.showFieldErrors(checked.errors);
  if (!checked.ok) return;
  view.renderPredictLoading(true);
  try {
    view.renderPredictResult(await api.predict(checked.record));
  } catch (error) {
    if (error.kind === 'validation') {
      view.showFieldErrors(Object.fromEntries(error.fields.map((f) => [f.field, f.message])));
    }
    view.renderPredictError(error);
  } finally {
    view.renderPredictLoading(false);
  }
}

// ── balanceador ────────────────────────────────────────────────────────────────────

let batchCounter = 0;

async function probe(group, timeoutMs) {
  try {
    const result = await api.predict(EXAMPLES.tinto, { group, timeoutMs });
    return { ok: true, status: result.status, ms: result.ms, served_by: result.served_by };
  } catch (error) {
    return { ok: false, status: error.status, ms: error.ms ?? 0, served_by: null };
  }
}

async function runDistribution() {
  const total = Number($('#dist-count').value);
  const concurrency = Number($('#dist-conc').value);
  const button = $('#dist-run');
  button.disabled = true;
  batchCounter += 1;
  const group = { id: `reparto-${batchCounter}`, label: `Reparto: ${total} peticiones, concurrencia ${concurrency}` };
  const results = [];
  let sent = 0;
  const worker = async () => {
    while (sent < total) {
      sent += 1;
      results.push(await probe(group));
      view.renderDistribution(null, `${results.length} / ${total}`, distChart);
    }
  };
  await Promise.all(Array.from({ length: Math.min(concurrency, total) }, worker));
  view.renderDistribution(summarizeBatch(results), `${total} / ${total} · terminado a las ${formatClock(new Date())}`, distChart, (pod) => model.colorOf(pod));
  button.disabled = false;
}

let trafficTimer = null;
let trafficGroup = null;
let trafficDirty = false;
let trafficInFlight = 0;

function setTraffic(running) {
  model.traffic.running = running;
  clearInterval(trafficTimer);
  trafficTimer = null;
  if (!running) return;
  batchCounter += 1;
  trafficGroup = { id: `trafico-${batchCounter}`, label: `Tráfico continuo desde las ${formatClock(new Date())}` };
  const group = trafficGroup;
  trafficTimer = setInterval(async () => {
    if (trafficInFlight >= TRAFFIC_MAX_IN_FLIGHT) return;
    trafficInFlight += 1;
    const result = await probe(group, TRAFFIC_TIMEOUT_MS);
    trafficInFlight -= 1;
    model.recordTraffic(result);
    trafficDirty = true;
  }, TRAFFIC_INTERVAL_MS);
}

function paintTraffic() {
  if (trafficDirty) {
    trafficDirty = false;
    view.renderTraffic(model);
  }
  requestAnimationFrame(paintTraffic);
}

async function onDeletePod(name) {
  const confirmed = await view.confirmAction({
    title: 'Eliminar pod',
    text: `Se va a eliminar el pod ${name}. El Deployment creará un reemplazo; con el tráfico continuo activo se ve si alguna petición falla.`,
    kubectl: kubectlPreview.deletePod(name),
    okLabel: 'Eliminar',
  });
  if (!confirmed) return;
  const before = model.status;
  try {
    await monitor.deletePod(name);
    model.heal.start(name, before, Date.now());
    healBaseline = { failed: model.traffic.failed, total: model.traffic.ok + model.traffic.failed, running: model.traffic.running };
  } catch (error) {
    model.heal.fail(name, error.message);
  }
  poll();
}

// ── autoescalado ───────────────────────────────────────────────────────────────────

async function action(key, errorSelector, run) {
  busy[key] = true;
  view.renderActionError(errorSelector, null);
  renderCluster();
  try {
    await run();
  } catch (error) {
    view.renderActionError(errorSelector, error.message);
  } finally {
    busy[key] = false;
    await poll();
    renderCluster();
  }
}

const startLoad = () => action('load', '#load-error', () => monitor.startLoad({
  duration_seconds: Number($('#load-duration').value),
  threads: Number($('#load-threads').value),
  parallelism: Number($('#load-parallelism').value),
}));
const stopLoad = () => action('load', '#load-error', () => monitor.stopLoad());
const toggleHpa = () => action('hpa', '#scale-error', () => monitor.setHpa($('#hpa-switch').checked));
const applyScale = () => action('scale', '#scale-error', () => monitor.scale(Number($('#scale-select').value)));

// ── arranque ───────────────────────────────────────────────────────────────────────

function start() {
  view.renderFields();
  view.fillForm(EXAMPLES.tinto);
  distChart = createDistributionChart($('#dist-chart'));
  hpaChart = createHpaChart($('#hpa-chart'));
  createConsoleView(model.console, { exportSession });

  $('#predict-form').addEventListener('submit', onPredict);
  $('#example-tinto').addEventListener('click', () => view.fillForm(EXAMPLES.tinto));
  $('#example-blanco').addEventListener('click', () => view.fillForm(EXAMPLES.blanco));

  $('#dist-run').addEventListener('click', runDistribution);
  $('#traffic-switch').addEventListener('change', (event) => setTraffic(event.target.checked));
  $('#traffic-reset').addEventListener('click', () => { model.resetTraffic(); view.renderTraffic(model); });
  $('#pods-body').addEventListener('click', (event) => {
    const button = event.target.closest('[data-delete-pod]');
    if (button) onDeletePod(button.dataset.deletePod);
  });

  $('#load-start').addEventListener('click', startLoad);
  $('#load-stop').addEventListener('click', stopLoad);
  $('#hpa-switch').addEventListener('change', toggleHpa);
  $('#scale-apply').addEventListener('click', applyScale);
  $('#scale-select').addEventListener('change', renderCluster);
  $('#cycle-verdict').addEventListener('click', (event) => {
    if (event.target.id === 'cycle-download') {
      downloadJson(`wine-ciclo-hpa-${new Date().toISOString().replace(/[:.]/g, '-')}.json`, model.cycleRecord());
    }
  });

  requestAnimationFrame(paintTraffic);
  poll();
  setInterval(poll, POLL_SECONDS * 1000);

  // Para guardar evidencia sin pasar por el diálogo de descarga.
  window.wineUI = { model, exportSession, exportCycle: () => model.cycleRecord() };
}

start();
