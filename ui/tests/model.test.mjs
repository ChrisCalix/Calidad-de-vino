import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  AppModel, ConsoleLog, CycleTracker, EXAMPLES, FEATURES, HealTracker, History, entryClass, explainCondition, hpaGuide,
  indicator, kubectlOf, percentile, scaleDownPlan, scaleUpEstimate, statusClass, summarizeBatch, validateRecord,
} from '../static/js/model.js';

const HPA = {
  exists: true, min_replicas: 2, max_replicas: 3, target_cpu_percent: 60, current_cpu_percent: 4,
  current_replicas: 2, desired_replicas: 2, conditions: [],
  behavior: {
    scale_up: { stabilization_window_seconds: 0, policies: [{ type: 'Pods', value: 1, period_seconds: 30 }] },
    scale_down: { stabilization_window_seconds: 60, policies: [{ type: 'Pods', value: 1, period_seconds: 30 }] },
  },
};
const status = (over = {}) => ({
  deployment: { desired: 2, current: 2, ready: 2, available: 2 },
  pods: [{ name: 'a', ready: true }, { name: 'b', ready: true }],
  hpa: HPA, load: { active: false }, avisos: [], ...over,
});
const sample = (t, current, load, extra = {}) => ({ t: t * 1000, current, ready: current, desired: current, cpu: 5, target: 60, load, ...extra });

test('validateRecord acepta los ejemplos y devuelve las 11 variables en orden', () => {
  for (const example of Object.values(EXAMPLES)) {
    const result = validateRecord(Object.fromEntries(FEATURES.map((f) => [f, String(example[f])])));
    assert.equal(result.ok, true);
    assert.deepEqual(Object.keys(result.record), FEATURES);
  }
});

test('validateRecord señala vacíos, texto y fuera de rango; acepta coma decimal', () => {
  const values = { ...EXAMPLES.tinto, alcohol: '', ph: 'abc', density: '2', chlorides: '0,08' };
  const result = validateRecord(values);
  assert.equal(result.ok, false);
  assert.equal(result.record, null);
  assert.deepEqual(Object.keys(result.errors).sort(), ['alcohol', 'density', 'ph']);
  assert.match(result.errors.density, /entre 0.98 y 1.05/);
});

test('percentile y summarizeBatch: reparto, latencias y veredicto', () => {
  assert.equal(percentile([], 95), null);
  assert.equal(percentile([10, 20, 30, 40], 50), 20);
  const results = [
    ...Array.from({ length: 6 }, (_, i) => ({ ok: true, status: 200, ms: 10 + i, served_by: 'pod-a' })),
    ...Array.from({ length: 3 }, () => ({ ok: true, status: 200, ms: 30, served_by: 'pod-b' })),
    { ok: false, status: 503, ms: 5, served_by: null },
  ];
  const summary = summarizeBatch(results);
  assert.deepEqual(summary.byPod, { 'pod-a': 6, 'pod-b': 3 });
  assert.deepEqual(summary.byCode, { 200: 9, 503: 1 });
  assert.equal(summary.failed, 1);
  assert.equal(summary.share['pod-a'].toFixed(1), '66.7');
  assert.equal(summary.p95Ms, 30);
  assert.deepEqual(summary.verdict, { ok: true, text: 'Balanceo OK: 2 pods distintos atendieron' });
  assert.equal(summarizeBatch(results.slice(0, 6)).verdict.text, 'Solo respondió 1 pod');
  assert.equal(summarizeBatch([{ ok: false, status: 0, ms: 1 }]).byCode.red, 1);
});

test('indicator: verde, ámbar o rojo según avisos y monitor', () => {
  assert.equal(indicator(status(), null).color, 'green');
  assert.equal(indicator(status({ avisos: [{ level: 'warn', message: 'x' }] }), null).color, 'amber');
  assert.equal(indicator(status({ avisos: [{ level: 'warn' }, { level: 'error' }] }), null).color, 'red');
  assert.equal(indicator(status(), 'caído').color, 'red');
  assert.equal(indicator(null, null).color, 'amber');
  assert.equal(indicator(status({ deployment: { desired: 3, ready: 2 } }), null).color, 'amber');
});

test('explainCondition traduce las condiciones del HPA', () => {
  assert.equal(explainCondition({ type: 'ScalingActive', status: 'False' }).ok, false);
  assert.match(explainCondition({ type: 'ScalingActive', status: 'False' }).text, /unknown/);
  assert.match(explainCondition({ type: 'ScalingLimited', status: 'True', reason: 'TooManyReplicas' }).text, /máximo/);
  assert.equal(explainCondition({ type: 'AbleToScale', status: 'True' }).ok, true);
});

test('la guía se calcula con el behavior del HPA', () => {
  assert.equal(scaleUpEstimate(HPA), 30);
  const end = Date.UTC(2026, 11, 8, 12, 0, 0);
  const plan = scaleDownPlan(HPA, 3, end);
  assert.deepEqual([plan.window, plan.perStep, plan.period, plan.steps, plan.seconds], [60, 1, 30, 1, 90]);
  assert.equal(scaleDownPlan(HPA, 4, end).seconds, 120);
  assert.equal(scaleDownPlan(HPA, 2, end).seconds, 0);

  assert.match(hpaGuide(status({ load: { active: true, elapsed_seconds: 10 } }), end, null), /subir en unos 20 s/);
  const down = hpaGuide(status({ deployment: { desired: 3 } }), end, end);
  assert.match(down, /ventana de 60 s y retira 1 pod cada 30 s: volverá al mínimo hacia las \d\d:\d\d:\d\d/);
  assert.match(hpaGuide(status({ hpa: { exists: false } }), end, null), /HPA apagado/);
});

test('History marca el inicio y el fin de la carga y recorta la ventana', () => {
  const history = new History(60);
  history.push(sample(0, 2, false));
  history.push(sample(3, 2, true));
  history.push(sample(6, 3, true));
  history.push(sample(9, 3, false));
  assert.deepEqual(history.marks.map((m) => [m.t, m.label]), [[3000, 'inicio carga'], [9000, 'fin carga']]);
  assert.equal(history.lastLoadEnd(), 9000);
  history.push(sample(100, 2, false));
  assert.equal(history.samples.length, 1);
  assert.equal(history.marks.length, 0);
});

test('CycleTracker: subió y volvió al mínimo', () => {
  const tracker = new CycleTracker();
  assert.equal(tracker.feed(sample(0, 2, false)), null);
  assert.equal(tracker.feed(sample(3, 2, true)), null);
  assert.equal(tracker.feed(sample(60, 3, true)), null);
  assert.equal(tracker.feed(sample(153, 3, false)), null);
  // Aún no: el Deployment ya quiere 2 pero queda un pod de más terminando.
  assert.equal(tracker.feed(sample(240, 3, false, { desired: 2 })), null);
  const closed = tracker.feed(sample(258, 2, false));
  assert.equal(closed.ok, true);
  assert.equal(closed.text, 'Subió de 2 a 3 y volvió a 2 en 4 min 15 s');
  assert.equal(closed.samples.length, 5);
  assert.equal(tracker.current, null);
  assert.equal(tracker.last, closed);
});

test('CycleTracker: la carga terminó sin que subieran las réplicas', () => {
  const tracker = new CycleTracker();
  tracker.feed(sample(0, 2, true));
  assert.equal(tracker.feed(sample(30, 2, false)), null);
  const closed = tracker.feed(sample(91, 2, false));
  assert.equal(closed.ok, false);
  assert.match(closed.text, /no pasaron de 2/);
});

test('HealTracker mide hasta que el reemplazo queda listo', () => {
  const heal = new HealTracker();
  heal.start('a', status(), 1000);
  const during = status({ deployment: { desired: 2, ready: 1 }, pods: [{ name: 'b', ready: true }, { name: 'c', ready: false }] });
  assert.equal(heal.feed(during, 4000), null);
  const after = status({ pods: [{ name: 'b', ready: true }, { name: 'c', ready: true }] });
  assert.deepEqual(heal.feed(after, 13500), { deleted: 'a', replacement: 'c', seconds: 12.5 });
  assert.equal(heal.active, null);

  heal.fail('c', 'pods "c" not found');
  assert.equal(heal.last, null);
  assert.match(heal.error, /No se pudo eliminar c: pods "c" not found/);
  heal.start('b', status(), 0);
  assert.equal(heal.error, null);
});

test('una acción que falla va en rojo aunque sea un 4xx; una lectura o predicción, en ámbar', () => {
  assert.equal(entryClass('action', 404), 'err');
  assert.equal(entryClass('action', 409), 'err');
  assert.equal(entryClass('action', 200), 'ok');
  assert.equal(entryClass('prediction', 422), 'warn');
  assert.equal(entryClass('read', 404), 'warn');
  const log = new ConsoleLog(() => 0);
  const entry = log.add({ kind: 'action', title: 'Eliminar pod x', http: { method: 'DELETE', path: '/monitor/pods/x', status: 404, ms: 9 }, k8s: [] });
  assert.equal(log.severity(entry), 'err');
});

test('statusClass y kubectlOf', () => {
  assert.deepEqual([200, 201, 404, 409, 500, 0].map((s) => statusClass(s)), ['ok', 'ok', 'warn', 'warn', 'err', 'err']);
  assert.equal(statusClass(200, 'error de red'), 'err');
  assert.deepEqual(kubectlOf([{ kubectl: 'a' }, { kubectl: 'b' }, { kubectl: 'a' }]), ['a', 'b']);
});

test('ConsoleLog: el sondeo es una sola entrada que se actualiza', () => {
  let now = 1000;
  const log = new ConsoleLog(() => now);
  const event = (status, ms) => ({
    kind: 'read', title: 'Estado', poll: 'monitor-status', intervalSeconds: 3,
    http: { method: 'GET', path: '/monitor/status', status, ms }, k8s: [{ kubectl: 'k get pods' }],
  });
  log.add(event(200, 41));
  now = 4000;
  log.add(event(502, 9));
  assert.equal(log.entries.length, 1);
  const [entry] = log.entries;
  assert.deepEqual([entry.type, entry.count, entry.failures, entry.http.status, entry.time, entry.lastTime], ['poll', 2, 1, 502, 1000, 4000]);
});

test('ConsoleLog: un lote se resume por pod y por código', () => {
  const log = new ConsoleLog(() => 0);
  const seen = [];
  log.subscribe((entry) => seen.push(entry.id));
  const group = { id: 'reparto-1', label: 'Reparto: 3 peticiones' };
  const send = (status, pod) => log.add({ kind: 'prediction', group, http: { method: 'POST', path: '/api/predict', status, ms: 5, served_by: pod }, k8s: [] });
  send(200, 'pod-a'); send(200, 'pod-b'); send(200, 'pod-a'); send(0, null);
  assert.equal(log.entries.length, 1);
  const [entry] = log.entries;
  assert.deepEqual(entry.byPod, { 'pod-a': 2, 'pod-b': 1 });
  assert.deepEqual(entry.byCode, { 200: 3, red: 1 });
  assert.equal(entry.total, 4);
  assert.equal(entry.details.length, 4);
  assert.equal(log.severity(entry), 'err');
  assert.deepEqual(seen, [1, 1, 1, 1]);
});

test('ConsoleLog: filtros, limpiar y exportar con los comandos kubectl', () => {
  const log = new ConsoleLog(() => Date.UTC(2026, 11, 8));
  log.add({ kind: 'action', title: 'Eliminar pod x', http: { method: 'DELETE', path: '/monitor/pods/x', status: 200, ms: 80 },
    k8s: [{ verb: 'GET', kubectl: 'kubectl -n wine-mlops get pod x --show-labels' }, { verb: 'DELETE', kubectl: 'kubectl -n wine-mlops delete pod x' }] });
  log.add({ kind: 'prediction', title: 'Predicción', http: { method: 'POST', path: '/api/predict', status: 200, ms: 20, served_by: 'p' }, k8s: [] });
  assert.equal(log.visible({ prediction: false }).length, 1);
  assert.equal(log.visible({}).length, 2);
  const exported = log.export({ origin: 'http://localhost:8081' });
  assert.equal(exported.origin, 'http://localhost:8081');
  assert.deepEqual(exported.entries[0].kubectl, ['kubectl -n wine-mlops get pod x --show-labels', 'kubectl -n wine-mlops delete pod x']);
  assert.equal(exported.entries[0].time, '2026-12-08T00:00:00.000Z');
  log.clear();
  assert.equal(log.entries.length, 0);
});

test('AppModel: historia, colores estables, tráfico y registro del ciclo', () => {
  let now = 0;
  const model = new AppModel(() => now);
  const run = (seconds, over) => { now = seconds * 1000; return model.setStatus(status(over)); };
  run(0);
  run(3, { load: { active: true } });
  run(60, { load: { active: true }, deployment: { desired: 3, current: 3, ready: 3 }, hpa: { ...HPA, desired_replicas: 3 } });
  run(150, { deployment: { desired: 3, current: 3, ready: 3 }, hpa: { ...HPA, desired_replicas: 3 } });
  const { closedCycle } = run(250);
  assert.equal(closedCycle.text, 'Subió de 2 a 3 y volvió a 2 en 4 min 7 s');
  assert.equal(model.history.samples.length, 5);
  assert.equal(model.colorOf('a'), model.colorOf('a'));
  assert.notEqual(model.colorOf('a'), model.colorOf('b'));

  model.events = [{ time: new Date(60_000).toISOString(), reason: 'SuccessfulRescale' }, { time: new Date(900_000).toISOString(), reason: 'Otro' }];
  const record = model.cycleRecord();
  assert.equal(record.replicas_pico, 3);
  assert.equal(record.duracion_segundos, 247);
  assert.deepEqual(record.eventos.map((e) => e.reason), ['SuccessfulRescale']);
  assert.equal(record.muestras.length, 4);

  model.recordTraffic({ ok: true, served_by: 'a', status: 200 });
  model.recordTraffic({ ok: false, status: 502 });
  assert.deepEqual([model.traffic.ok, model.traffic.failed, model.traffic.timeline.length], [1, 1, 2]);
  model.setMonitorError('caído');
  assert.equal(indicator(model.status, model.monitorError).color, 'red');
});
