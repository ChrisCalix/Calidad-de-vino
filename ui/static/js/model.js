// Estado y reglas de la interfaz. Sin DOM ni red: todo aquí se prueba con node --test.

export const FEATURES = [
  'fixed_acidity', 'volatile_acidity', 'citric_acid', 'residual_sugar', 'chlorides',
  'free_sulfur_dioxide', 'total_sulfur_dioxide', 'density', 'ph', 'sulphates', 'alcohol',
];

// Mismos límites que valida la API (wine.data.schema.RANGES).
export const RANGES = {
  fixed_acidity: [2.0, 20.0],
  volatile_acidity: [0.0, 2.5],
  citric_acid: [0.0, 2.0],
  residual_sugar: [0.0, 100.0],
  chlorides: [0.0, 1.0],
  free_sulfur_dioxide: [0.0, 400.0],
  total_sulfur_dioxide: [0.0, 600.0],
  density: [0.98, 1.05],
  ph: [2.5, 4.5],
  sulphates: [0.0, 2.5],
  alcohol: [7.0, 16.0],
};

export const LABELS = {
  fixed_acidity: 'Acidez fija (g/L)',
  volatile_acidity: 'Acidez volátil (g/L)',
  citric_acid: 'Ácido cítrico (g/L)',
  residual_sugar: 'Azúcar residual (g/L)',
  chlorides: 'Cloruros (g/L)',
  free_sulfur_dioxide: 'SO₂ libre (mg/L)',
  total_sulfur_dioxide: 'SO₂ total (mg/L)',
  density: 'Densidad (g/mL)',
  ph: 'pH',
  sulphates: 'Sulfatos (g/L)',
  alcohol: 'Alcohol (% vol.)',
};

// Registros de docs/examples/red_wine.json y white_wine.json.
export const EXAMPLES = {
  tinto: {
    fixed_acidity: 7.9, volatile_acidity: 0.35, citric_acid: 0.46, residual_sugar: 3.6,
    chlorides: 0.078, free_sulfur_dioxide: 15.0, total_sulfur_dioxide: 37.0, density: 0.9973,
    ph: 3.35, sulphates: 0.86, alcohol: 12.8,
  },
  blanco: {
    fixed_acidity: 7.0, volatile_acidity: 0.27, citric_acid: 0.36, residual_sugar: 20.7,
    chlorides: 0.045, free_sulfur_dioxide: 45.0, total_sulfur_dioxide: 170.0, density: 1.001,
    ph: 3.0, sulphates: 0.45, alcohol: 8.8,
  },
};

/** Valida los 11 campos del formulario (texto) y devuelve el registro numérico. */
export function validateRecord(values) {
  const record = {};
  const errors = {};
  for (const name of FEATURES) {
    const raw = String(values[name] ?? '').trim().replace(',', '.');
    const number = Number(raw);
    const [low, high] = RANGES[name];
    if (raw === '') errors[name] = 'Falta este valor.';
    else if (!Number.isFinite(number)) errors[name] = 'Debe ser un número.';
    else if (number < low || number > high) errors[name] = `Debe estar entre ${low} y ${high}.`;
    else record[name] = number;
  }
  const ok = Object.keys(errors).length === 0;
  return { ok, record: ok ? record : null, errors };
}

// ── formato ────────────────────────────────────────────────────────────────────────

const two = (n) => String(n).padStart(2, '0');

export function formatClock(date) {
  const d = date instanceof Date ? date : new Date(date);
  return `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
}

export function formatAge(seconds) {
  if (seconds == null) return '—';
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  return `${Math.floor(seconds / 3600)} h ${Math.floor((seconds % 3600) / 60)} min`;
}

export function formatDuration(seconds) {
  const s = Math.max(Math.round(seconds), 0);
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}

// ── estadísticas de un lote de peticiones ──────────────────────────────────────────

export function percentile(values, p) {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const rank = Math.ceil((p / 100) * sorted.length) - 1;
  return sorted[Math.min(Math.max(rank, 0), sorted.length - 1)];
}

/** results: [{ok, status, ms, served_by}] -> reparto por pod, latencias y veredicto. */
export function summarizeBatch(results) {
  const byPod = {};
  const byCode = {};
  const times = [];
  let ok = 0;
  for (const r of results) {
    const code = r.status ? String(r.status) : 'red';
    byCode[code] = (byCode[code] || 0) + 1;
    if (r.ok) {
      ok += 1;
      times.push(r.ms);
      byPod[r.served_by] = (byPod[r.served_by] || 0) + 1;
    }
  }
  const pods = Object.keys(byPod).sort();
  const share = Object.fromEntries(pods.map((pod) => [pod, ok ? (byPod[pod] * 100) / ok : 0]));
  const meanMs = times.length ? times.reduce((a, b) => a + b, 0) / times.length : null;
  let verdict;
  if (results.length === 0) verdict = { ok: false, text: 'Sin peticiones.' };
  else if (pods.length >= 2) verdict = { ok: true, text: `Balanceo OK: ${pods.length} pods distintos atendieron` };
  else if (pods.length === 1) verdict = { ok: false, text: 'Solo respondió 1 pod' };
  else verdict = { ok: false, text: 'Ningún pod respondió' };
  return {
    total: results.length, ok, failed: results.length - ok, byPod, byCode, share, pods,
    meanMs, p95Ms: percentile(times, 95), verdict,
  };
}

// ── barra superior ─────────────────────────────────────────────────────────────────

/** Verde, ámbar o rojo según los avisos de /monitor/status. */
export function indicator(status, monitorError) {
  if (monitorError) return { color: 'red', text: 'Monitor sin respuesta' };
  if (!status) return { color: 'amber', text: 'Consultando…' };
  const avisos = status.avisos || [];
  if (avisos.some((a) => a.level === 'error')) return { color: 'red', text: `${avisos.length} aviso(s)` };
  if (avisos.length > 0) return { color: 'amber', text: `${avisos.length} aviso(s)` };
  const d = status.deployment;
  if (d && d.ready < d.desired) return { color: 'amber', text: 'Pods arrancando' };
  return { color: 'green', text: 'Todo en orden' };
}

// ── HPA: explicaciones y previsiones ───────────────────────────────────────────────

const CONDITION_TEXT = {
  AbleToScale: {
    True: 'Puede escalar: no hay ningún bloqueo para cambiar el número de réplicas.',
    False: 'No puede escalar ahora mismo.',
  },
  ScalingActive: {
    True: 'Está midiendo la CPU y calculando réplicas.',
    False: 'No puede calcular réplicas: no recibe la métrica de CPU (<unknown>).',
  },
  ScalingLimited: {
    True: 'Quiere salirse del rango y el mínimo o el máximo lo frenan.',
    False: 'El número deseado está dentro del rango mínimo–máximo.',
  },
};

export function explainCondition(condition) {
  let text = CONDITION_TEXT[condition.type]?.[condition.status] ?? `${condition.type}: ${condition.status}`;
  if (condition.type === 'ScalingLimited' && condition.status === 'True') {
    if (condition.reason === 'TooFewReplicas') text = 'La carga pediría menos pods, pero no baja del mínimo.';
    if (condition.reason === 'TooManyReplicas') text = 'La carga pediría más pods, pero no pasa del máximo.';
  }
  return { type: condition.type, ok: condition.type === 'ScalingLimited' ? true : condition.status === 'True', text };
}

// metrics-server mide cada 15 s y el HPA recalcula cada 15 s: hasta 30 s de retraso.
export const METRICS_LAG_SECONDS = 30;

function podsPolicy(rules) {
  const policy = (rules?.policies || []).find((p) => p.type === 'Pods') || { value: 1, period_seconds: 15 };
  return { value: policy.value || 1, period: policy.period_seconds || 15 };
}

/** Segundos aproximados entre iniciar la carga y que el HPA pida el primer pod. */
export function scaleUpEstimate(hpa) {
  const window = hpa?.behavior?.scale_up?.stabilization_window_seconds ?? 0;
  return METRICS_LAG_SECONDS + window;
}

/**
 * Cuándo volverá al mínimo si la carga terminó en `loadEndMs` y hay `replicas` pods:
 * la CPU tarda en reflejarse, luego la ventana de estabilización y después una bajada
 * por periodo.
 */
export function scaleDownPlan(hpa, replicas, loadEndMs) {
  const rules = hpa?.behavior?.scale_down;
  const window = rules?.stabilization_window_seconds ?? 300;
  const { value, period } = podsPolicy(rules);
  const extra = Math.max(replicas - (hpa?.min_replicas ?? replicas), 0);
  const steps = Math.ceil(extra / value);
  const seconds = extra === 0 ? 0 : METRICS_LAG_SECONDS + window + Math.max(steps - 1, 0) * period;
  return { window, perStep: value, period, steps, seconds, eta: new Date(loadEndMs + seconds * 1000) };
}

export function hpaGuide(status, nowMs, loadEndMs) {
  const hpa = status?.hpa;
  if (!hpa?.exists) return 'HPA apagado: las réplicas solo cambian con el escalado manual.';
  const load = status.load;
  const replicas = status.deployment?.desired ?? hpa.current_replicas ?? hpa.min_replicas;
  if (load?.active) {
    if (replicas >= hpa.max_replicas) {
      return `Ya está en el máximo (${hpa.max_replicas}). Cuando termine la carga empezará la bajada.`;
    }
    const wait = scaleUpEstimate(hpa);
    const left = Math.max(wait - (load.elapsed_seconds ?? 0), 0);
    return left > 0
      ? `Debería empezar a subir en unos ${left} s: metrics-server mide cada 15 s y el HPA recalcula cada 15 s.`
      : 'La subida debería verse ya: si la CPU supera el objetivo, el HPA añade 1 pod por periodo.';
  }
  if (replicas > hpa.min_replicas && loadEndMs) {
    const plan = scaleDownPlan(hpa, replicas, loadEndMs);
    return `La bajada empieza tras la ventana de ${plan.window} s y retira ${plan.perStep} pod cada ${plan.period} s: `
      + `volverá al mínimo hacia las ${formatClock(plan.eta)}. Mientras tanto es espera, no una falla.`;
  }
  if (replicas > hpa.min_replicas) {
    return `Hay ${replicas} réplicas y el mínimo es ${hpa.min_replicas}: bajará cuando la CPU lleve `
      + `${hpa.behavior?.scale_down?.stabilization_window_seconds ?? 300} s por debajo del objetivo.`;
  }
  return `En reposo con ${replicas} réplicas. Al iniciar la carga debería empezar a subir en unos ${scaleUpEstimate(hpa)} s.`;
}

// ── historia para la gráfica ───────────────────────────────────────────────────────

export const HISTORY_SECONDS = 30 * 60;

export function sampleOf(status, nowMs) {
  const hpa = status.hpa?.exists ? status.hpa : null;
  return {
    t: nowMs,
    current: status.deployment?.current ?? null,
    ready: status.deployment?.ready ?? null,
    desired: hpa?.desired_replicas ?? status.deployment?.desired ?? null,
    cpu: hpa?.current_cpu_percent ?? null,
    target: hpa?.target_cpu_percent ?? null,
    min: hpa?.min_replicas ?? null,
    max: hpa?.max_replicas ?? null,
    load: Boolean(status.load?.active),
  };
}

export class History {
  constructor(maxSeconds = HISTORY_SECONDS) {
    this.maxSeconds = maxSeconds;
    this.samples = [];
    this.marks = [];
  }

  push(sample) {
    const previous = this.samples.at(-1);
    if (previous && previous.load !== sample.load) {
      this.marks.push({ t: sample.t, label: sample.load ? 'inicio carga' : 'fin carga', start: sample.load });
    }
    this.samples.push(sample);
    const limit = sample.t - this.maxSeconds * 1000;
    while (this.samples.length && this.samples[0].t < limit) this.samples.shift();
    this.marks = this.marks.filter((mark) => mark.t >= limit);
  }

  lastLoadEnd() {
    const mark = [...this.marks].reverse().find((m) => !m.start);
    return mark ? mark.t : null;
  }
}

// ── veredicto de un ciclo de autoescalado ──────────────────────────────────────────

// Si la carga terminó hace esto y las réplicas nunca subieron, el ciclo se da por fallido.
const NO_RISE_GRACE_MS = 60_000;

export class CycleTracker {
  constructor() {
    this.current = null;
    this.last = null;
  }

  /** Recibe cada muestra; devuelve el ciclo recién cerrado o null. */
  feed(sample) {
    if (sample.current == null) return null;
    if (!this.current) {
      if (!sample.load) return null;
      this.current = {
        startedAt: sample.t, from: sample.current, peak: sample.current, loadEndedAt: null,
        peakAt: null, samples: [],
      };
    }
    const cycle = this.current;
    cycle.samples.push(sample);
    if (sample.current > cycle.peak) {
      cycle.peak = sample.current;
      cycle.peakAt = sample.t;
    }
    if (!sample.load && cycle.loadEndedAt == null) cycle.loadEndedAt = sample.t;
    if (sample.load) cycle.loadEndedAt = null;
    if (cycle.loadEndedAt == null) return null;

    const rose = cycle.peak > cycle.from;
    const back = sample.current === cycle.from && sample.ready === cycle.from && sample.desired === cycle.from;
    if (rose && back) return this.#close(sample.t, true);
    if (!rose && sample.t - cycle.loadEndedAt >= NO_RISE_GRACE_MS) return this.#close(sample.t, false);
    return null;
  }

  #close(endedAt, ok) {
    const cycle = this.current;
    const seconds = Math.round((endedAt - cycle.startedAt) / 1000);
    const minutes = Math.floor(seconds / 60);
    const took = minutes ? `${minutes} min ${seconds % 60} s` : `${seconds} s`;
    this.last = {
      ...cycle, endedAt, ok, seconds,
      text: ok
        ? `Subió de ${cycle.from} a ${cycle.peak} y volvió a ${cycle.from} en ${took}`
        : `La carga terminó y las réplicas no pasaron de ${cycle.from}: revisa los avisos y la CPU frente al objetivo`,
    };
    this.current = null;
    return this.last;
  }
}

// ── autorreparación ────────────────────────────────────────────────────────────────

export class HealTracker {
  constructor() {
    this.active = null;
    this.last = null;
    this.error = null;
  }

  /** El borrado falló: se muestra el motivo en vez del último resultado. */
  fail(podName, message) {
    this.active = null;
    this.last = null;
    this.error = `No se pudo eliminar ${podName}: ${message}`;
  }

  start(podName, status, nowMs) {
    this.error = null;
    this.active = {
      deleted: podName, startedAt: nowMs,
      known: new Set((status?.pods || []).map((pod) => pod.name)),
    };
    this.last = null;
  }

  /** Se repuso cuando hay un pod nuevo listo y el Deployment vuelve a tener todos los listos. */
  feed(status, nowMs) {
    if (!this.active || !status?.deployment) return null;
    const replacement = status.pods.find((pod) => !this.active.known.has(pod.name) && pod.ready);
    if (!replacement || status.deployment.ready < status.deployment.desired) return null;
    this.last = {
      deleted: this.active.deleted, replacement: replacement.name,
      seconds: Math.round((nowMs - this.active.startedAt) / 100) / 10,
    };
    this.active = null;
    return this.last;
  }
}

// ── consola de ejecución ───────────────────────────────────────────────────────────

export const CONSOLE_KINDS = { prediction: 'Predicción', read: 'Lectura', action: 'Acción' };
const MAX_ENTRIES = 400;
const MAX_GROUP_DETAILS = 500;

export function statusClass(status, error) {
  if (error || !status || status >= 500) return 'err';
  if (status >= 400) return 'warn';
  return 'ok';
}

/** Como statusClass, pero una ACCIÓN que falla va siempre en rojo, también con un 4xx. */
export function entryClass(kind, status, error) {
  const base = statusClass(status, error);
  return kind === 'action' && base === 'warn' ? 'err' : base;
}

/** Comandos kubectl de una traza, sin repetir y en orden. */
export function kubectlOf(trace) {
  return [...new Set((trace || []).map((call) => call.kubectl))];
}

/**
 * Lista cronológica de lo ejecutado. Cada evento llega desde un adaptador con la forma
 * {kind, title, http: {...}, k8s: [...], poll?, group?}:
 *  - poll: clave del sondeo periódico; se mantiene UNA entrada que se va actualizando;
 *  - group: {id, label}; todas las peticiones del lote se resumen en UNA entrada.
 */
export class ConsoleLog {
  constructor(now = () => Date.now()) {
    this.now = now;
    this.entries = [];
    this.nextId = 1;
    this.listeners = new Set();
    this.startedAt = now();
  }

  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  #emit(entry) {
    for (const listener of this.listeners) listener(entry);
  }

  add(event) {
    const time = this.now();
    let entry;
    if (event.poll) {
      entry = this.entries.find((e) => e.poll === event.poll);
      if (!entry) entry = this.#push({ type: 'poll', poll: event.poll, kind: event.kind, title: event.title, time, count: 0, failures: 0 });
      entry.count += 1;
      if (statusClass(event.http.status, event.http.error) !== 'ok') entry.failures += 1;
      entry.lastTime = time;
      entry.intervalSeconds = event.intervalSeconds ?? entry.intervalSeconds;
      entry.http = event.http;
      entry.k8s = event.k8s || [];
    } else if (event.group) {
      entry = this.entries.find((e) => e.groupId === event.group.id);
      if (!entry) {
        entry = this.#push({
          type: 'group', groupId: event.group.id, kind: event.kind, title: event.group.label, time,
          total: 0, byPod: {}, byCode: {}, details: [], dropped: 0, sample: null,
        });
      }
      const code = event.http.status ? String(event.http.status) : 'red';
      entry.total += 1;
      entry.byCode[code] = (entry.byCode[code] || 0) + 1;
      if (event.http.served_by) entry.byPod[event.http.served_by] = (entry.byPod[event.http.served_by] || 0) + 1;
      entry.lastTime = time;
      entry.sample = entry.sample || event.http;
      entry.details.push({ time, status: event.http.status, ms: event.http.ms, served_by: event.http.served_by, error: event.http.error });
      if (entry.details.length > MAX_GROUP_DETAILS) {
        entry.details.shift();
        entry.dropped += 1;
      }
    } else {
      entry = this.#push({ type: 'single', kind: event.kind, title: event.title, time, http: event.http, k8s: event.k8s || [] });
    }
    this.#emit(entry);
    return entry;
  }

  #push(entry) {
    entry.id = this.nextId++;
    this.entries.push(entry);
    if (this.entries.length > MAX_ENTRIES) {
      const index = this.entries.findIndex((e) => e.type === 'single');
      this.entries.splice(index >= 0 ? index : 0, 1);
    }
    return entry;
  }

  clear() {
    this.entries = [];
    this.#emit(null);
  }

  visible(filters) {
    return this.entries.filter((entry) => filters[entry.kind] !== false);
  }

  /** Clase de color de una entrada (la peor de sus peticiones). */
  severity(entry) {
    if (entry.type === 'group') {
      const codes = Object.keys(entry.byCode);
      if (codes.some((c) => c === 'red' || Number(c) >= 500)) return 'err';
      return codes.some((c) => Number(c) >= 400) ? 'warn' : 'ok';
    }
    return entryClass(entry.kind, entry.http.status, entry.http.error);
  }

  /** Toda la sesión, para descargarla como evidencia. */
  export(extra = {}) {
    return {
      exported_at: new Date(this.now()).toISOString(),
      session_started_at: new Date(this.startedAt).toISOString(),
      ...extra,
      entries: this.entries.map((entry) => ({
        ...entry,
        time: new Date(entry.time).toISOString(),
        lastTime: entry.lastTime ? new Date(entry.lastTime).toISOString() : undefined,
        kubectl: entry.type === 'group' ? [] : kubectlOf(entry.k8s),
        details: entry.details?.map((d) => ({ ...d, time: new Date(d.time).toISOString() })),
      })),
    };
  }
}

// ── estado de la aplicación ────────────────────────────────────────────────────────

const POD_COLORS = ['#7b1e3a', '#1f77b4', '#2ca02c', '#ff7f0e', '#9467bd', '#17becf', '#8c564b', '#e377c2'];

export class AppModel {
  constructor(now = () => Date.now()) {
    this.now = now;
    this.status = null;
    this.monitorError = null;
    this.modelInfo = null;
    this.apiError = null;
    this.events = [];
    this.history = new History();
    this.cycle = new CycleTracker();
    this.heal = new HealTracker();
    this.console = new ConsoleLog(now);
    this.podColors = new Map();
    this.traffic = { running: false, ok: 0, failed: 0, timeline: [] };
  }

  setStatus(status) {
    this.status = status;
    this.monitorError = null;
    const sample = sampleOf(status, this.now());
    this.history.push(sample);
    const closedCycle = this.cycle.feed(sample);
    const healed = this.heal.feed(status, this.now());
    for (const pod of status.pods) this.colorOf(pod.name);
    return { closedCycle, healed };
  }

  setMonitorError(message) {
    this.monitorError = message;
  }

  colorOf(pod) {
    if (!this.podColors.has(pod)) {
      this.podColors.set(pod, POD_COLORS[this.podColors.size % POD_COLORS.length]);
    }
    return this.podColors.get(pod);
  }

  recordTraffic(result) {
    if (result.ok) this.traffic.ok += 1;
    else this.traffic.failed += 1;
    this.traffic.timeline.push({ t: this.now(), ok: result.ok, pod: result.served_by || null, status: result.status });
    if (this.traffic.timeline.length > 240) this.traffic.timeline.shift();
  }

  resetTraffic() {
    this.traffic = { running: this.traffic.running, ok: 0, failed: 0, timeline: [] };
  }

  /** Registro del último ciclo de autoescalado, para descargarlo como evidencia. */
  cycleRecord() {
    const cycle = this.cycle.last;
    if (!cycle) return null;
    const inWindow = (iso) => {
      const t = Date.parse(iso);
      return t >= cycle.startedAt - 5000 && t <= cycle.endedAt + 5000;
    };
    return {
      veredicto: cycle.text,
      ok: cycle.ok,
      replicas_inicio: cycle.from,
      replicas_pico: cycle.peak,
      inicio: new Date(cycle.startedAt).toISOString(),
      fin_carga: cycle.loadEndedAt ? new Date(cycle.loadEndedAt).toISOString() : null,
      pico: cycle.peakAt ? new Date(cycle.peakAt).toISOString() : null,
      fin: new Date(cycle.endedAt).toISOString(),
      duracion_segundos: cycle.seconds,
      hpa: this.status?.hpa ?? null,
      eventos: this.events.filter((event) => event.time && inWindow(event.time)),
      muestras: cycle.samples.map((s) => ({ ...s, hora: new Date(s.t).toISOString() })),
      acciones: this.console.export().entries.filter(
        (entry) => entry.kind === 'action' && inWindow(entry.time),
      ),
    };
  }
}
