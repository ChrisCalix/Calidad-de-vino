import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ApiError, createApiClient } from '../static/js/apiClient.js';
import { curlOf } from '../static/js/http.js';
import { EXAMPLES } from '../static/js/model.js';
import { MonitorError, createMonitorClient, kubectlPreview } from '../static/js/monitorClient.js';

const ORIGIN = 'http://localhost:8081';

/** fetch simulado: responde con (status, body) y recuerda cada llamada. */
function fakeFetch(status, body) {
  const calls = [];
  const impl = async (path, init) => {
    calls.push({ path, ...init });
    if (status === 'network') throw new TypeError('Failed to fetch');
    return { status, text: async () => (typeof body === 'string' ? body : JSON.stringify(body)) };
  };
  return { impl, calls };
}

function apiWith(status, body) {
  const fetch = fakeFetch(status, body);
  const traces = [];
  const client = createApiClient({ fetchImpl: fetch.impl, onTrace: (t) => traces.push(t), origin: ORIGIN });
  return { client, traces, calls: fetch.calls };
}

function monitorWith(status, body) {
  const fetch = fakeFetch(status, body);
  const traces = [];
  const client = createMonitorClient({ fetchImpl: fetch.impl, onTrace: (t) => traces.push(t), origin: ORIGIN });
  return { client, traces, calls: fetch.calls };
}

const PREDICTION = {
  predictions: [{ premium: 1, probability_premium: 0.83 }], model_version: '2', model_alias: 'champion',
  run_id: 'abc', served_by: 'wine-api-7795b6f954-h2rb7',
};

// ── apiClient ──────────────────────────────────────────────────────────────────────

test('predict envía {records:[...]} a /api/predict y publica la traza con served_by', async () => {
  const { client, traces, calls } = apiWith(200, PREDICTION);
  const result = await client.predict(EXAMPLES.tinto);

  assert.equal(calls[0].path, '/api/predict');
  assert.equal(calls[0].method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].body), { records: [EXAMPLES.tinto] });
  assert.equal(result.served_by, 'wine-api-7795b6f954-h2rb7');
  assert.equal(result.predictions[0].premium, 1);
  assert.equal(typeof result.ms, 'number');

  assert.equal(traces.length, 1);
  const [trace] = traces;
  assert.equal(trace.kind, 'prediction');
  assert.deepEqual([trace.http.method, trace.http.path, trace.http.status], ['POST', '/api/predict', 200]);
  assert.equal(trace.http.served_by, 'wine-api-7795b6f954-h2rb7');
  assert.deepEqual(trace.k8s, []);
  assert.ok(trace.http.curl.startsWith(`curl -s -X POST '${ORIGIN}/api/predict' -H 'Content-Type: application/json' -d '{"records":[{`));
});

test('predict con group y modelInfo con poll pasan la marca a la consola', async () => {
  const { client, traces } = apiWith(200, PREDICTION);
  await client.predict(EXAMPLES.tinto, { group: { id: 'reparto-1', label: 'Reparto' } });
  await client.modelInfo({ poll: 'api-model-info', intervalSeconds: 3 });
  assert.equal(traces[0].group.id, 'reparto-1');
  assert.deepEqual([traces[1].kind, traces[1].poll, traces[1].http.path], ['read', 'api-model-info', '/api/model-info']);
  assert.equal(traces[1].http.curl, `curl -s '${ORIGIN}/api/model-info'`);
});

test('422 de FastAPI se convierte en errores por campo', async () => {
  const detail = [{ loc: ['body', 'records', 0, 'alcohol'], msg: 'Input should be less than or equal to 16', type: 'less_than_equal' }];
  const { client, traces } = apiWith(422, { detail });
  const error = await client.predict(EXAMPLES.tinto).catch((e) => e);
  assert.ok(error instanceof ApiError);
  assert.deepEqual([error.kind, error.status], ['validation', 422]);
  assert.deepEqual(error.fields, [{ field: 'alcohol', message: 'Input should be less than or equal to 16' }]);
  assert.equal(traces[0].http.status, 422);
});

test('503 sin modelo, 502 de nginx y red caída se distinguen', async () => {
  const noModel = await apiWith(503, { detail: 'MlflowException: no responde' }).client.predict(EXAMPLES.tinto).catch((e) => e);
  assert.equal(noModel.kind, 'no_model');
  assert.match(noModel.message, /sin modelo cargado.*MlflowException/);

  const down = await apiWith(502, { detail: 'nginx no pudo conectar' }).client.predict(EXAMPLES.tinto).catch((e) => e);
  assert.deepEqual([down.kind, down.status], ['down', 502]);

  const html = await apiWith(500, '<html>Internal Server Error</html>').client.modelInfo().catch((e) => e);
  assert.deepEqual([html.kind, html.status], ['http', 500]);

  const { client, traces } = apiWith('network');
  const network = await client.predict(EXAMPLES.tinto).catch((e) => e);
  assert.deepEqual([network.kind, network.status], ['network', 0]);
  assert.equal(traces[0].http.status, 0);
  assert.match(traces[0].http.error, /error de red: Failed to fetch/);
});

// ── monitorClient ──────────────────────────────────────────────────────────────────

const TRACE = [
  { verb: 'GET', path: '/api/v1/namespaces/wine-mlops/pods/p1', kubectl: 'kubectl -n wine-mlops get pod p1 --show-labels', status: 200, duration_ms: 8 },
  { verb: 'DELETE', path: '/api/v1/namespaces/wine-mlops/pods/p1', kubectl: 'kubectl -n wine-mlops delete pod p1', status: 200, duration_ms: 12 },
];

test('cada método del monitor usa su verbo y su ruta', async () => {
  const { client, calls } = monitorWith(200, { trace: [] });
  await client.status();
  await client.events();
  await client.startLoad({ duration_seconds: 150, threads: 8, parallelism: 1 });
  await client.stopLoad();
  await client.deletePod('wine-api-abc');
  await client.setHpa(false);
  await client.scale(4);
  assert.deepEqual(calls.map((c) => `${c.method} ${c.path}`), [
    'GET /monitor/status', 'GET /monitor/events', 'POST /monitor/load', 'DELETE /monitor/load',
    'DELETE /monitor/pods/wine-api-abc', 'PUT /monitor/hpa', 'PUT /monitor/scale',
  ]);
  assert.deepEqual(JSON.parse(calls[2].body), { duration_seconds: 150, threads: 8, parallelism: 1 });
  assert.deepEqual(JSON.parse(calls[5].body), { enabled: false });
  assert.deepEqual(JSON.parse(calls[6].body), { replicas: 4 });
  assert.equal(calls[0].body, undefined);
});

test('la traza de Kubernetes que devuelve el monitor llega a la consola', async () => {
  const { client, traces } = monitorWith(200, { deleted: 'p1', trace: TRACE });
  const data = await client.deletePod('p1');
  assert.equal(data.deleted, 'p1');
  const [trace] = traces;
  assert.deepEqual([trace.kind, trace.title], ['action', 'Eliminar pod p1']);
  assert.deepEqual(trace.k8s, TRACE);
  assert.deepEqual([trace.http.method, trace.http.path, trace.http.status], ['DELETE', '/monitor/pods/p1', 200]);
  assert.equal(trace.http.curl, `curl -s -X DELETE '${ORIGIN}/monitor/pods/p1'`);
});

test('el sondeo de estado se publica como poll de lectura', async () => {
  const { client, traces } = monitorWith(200, { pods: [], trace: TRACE });
  await client.status({ poll: 'monitor-status', intervalSeconds: 3 });
  assert.deepEqual([traces[0].kind, traces[0].poll, traces[0].intervalSeconds], ['read', 'monitor-status', 3]);
});

test('errores del monitor: 404 con traza, 409, 422 y monitor caído', async () => {
  const failed = [{ ...TRACE[0], status: 404, error: 'pods "p1" not found' }];
  const missing = monitorWith(404, { detail: 'Kubernetes respondió: pods "p1" not found', trace: failed });
  const notFound = await missing.client.deletePod('p1').catch((e) => e);
  assert.ok(notFound instanceof MonitorError);
  assert.deepEqual([notFound.kind, notFound.status], ['not_found', 404]);
  assert.deepEqual(notFound.trace, failed);
  assert.equal(missing.traces[0].k8s[0].status, 404);
  assert.match(missing.traces[0].http.detail, /not found/);

  const conflict = await monitorWith(409, { detail: 'El HPA está activo', trace: [] }).client.scale(3).catch((e) => e);
  assert.deepEqual([conflict.kind, conflict.message], ['conflict', 'El HPA está activo']);

  const invalid = await monitorWith(422, { detail: [{ loc: ['body', 'threads'], msg: 'demasiados' }], trace: [] })
    .client.startLoad({ threads: 999 }).catch((e) => e);
  assert.deepEqual([invalid.kind, invalid.message], ['validation', 'threads: demasiados']);

  const down = await monitorWith(502, { detail: 'nginx no pudo conectar con el Service wine-monitor', trace: [] }).client.status().catch((e) => e);
  assert.equal(down.kind, 'down');

  const network = await monitorWith('network').client.status().catch((e) => e);
  assert.deepEqual([network.kind, network.status], ['network', 0]);
});

test('kubectlPreview: el comando que anuncia cada botón', () => {
  assert.equal(kubectlPreview.deletePod('p1'), 'kubectl -n wine-mlops delete pod p1');
  assert.equal(kubectlPreview.scale(4), 'kubectl -n wine-mlops scale deployment wine-api --replicas=4');
  assert.equal(kubectlPreview.setHpa(true), 'kubectl apply -f k8s/hpa/hpa.yaml');
  assert.equal(kubectlPreview.setHpa(false), 'kubectl -n wine-mlops delete hpa wine-api');
  assert.equal(kubectlPreview.stopLoad('wine-load-x'), 'kubectl -n wine-mlops delete job wine-load-x');
  assert.equal(kubectlPreview.startLoad(), 'kubectl -n wine-mlops create -f k8s/load/job.yaml');
});

test('curlOf escapa comillas simples', () => {
  assert.equal(curlOf('http://h', 'PUT', '/x', { a: "it's" }), `curl -s -X PUT 'http://h/x' -H 'Content-Type: application/json' -d '{"a":"it'\\''s"}'`);
});
