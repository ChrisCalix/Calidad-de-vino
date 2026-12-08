// Adaptador de wine-monitor. Es el ÚNICO módulo que conoce /monitor. Cada petición que
// pasa por aquí se publica en la consola con la traza que devolvió el monitor: las
// llamadas a la API de Kubernetes y su comando kubectl equivalente.

import { timedRequest } from './http.js';

export class MonitorError extends Error {
  /** kind: 'network' | 'down' | 'conflict' | 'not_found' | 'forbidden' | 'validation' | 'http' */
  constructor(kind, status, message, trace = []) {
    super(message);
    this.name = 'MonitorError';
    this.kind = kind;
    this.status = status;
    this.trace = trace;
  }
}

const KINDS = { 400: 'validation', 403: 'forbidden', 404: 'not_found', 409: 'conflict', 422: 'validation' };

export function toMonitorError(record) {
  const { status, data, error } = record;
  if (error) return new MonitorError('network', 0, `No se pudo contactar con wine-monitor (${error}).`);
  const trace = data?.trace ?? [];
  if (status === 502 || status === 503 || status === 504) {
    if (data?.detail && trace.length) return new MonitorError('http', status, String(data.detail), trace);
    return new MonitorError('down', status, `wine-monitor no responde (${status}).`, trace);
  }
  let detail = data?.detail;
  if (Array.isArray(detail)) detail = detail.map((item) => `${item.loc?.at(-1)}: ${item.msg}`).join('; ');
  return new MonitorError(KINDS[status] ?? 'http', status, String(detail ?? `wine-monitor respondió ${status}`), trace);
}

const K = 'kubectl -n wine-mlops';

/** El comando kubectl que ejecutará cada botón; se muestra al pasar el cursor, antes de pulsar. */
export const kubectlPreview = {
  deletePod: (name) => `${K} delete pod ${name}`,
  startLoad: () => `${K} create -f k8s/load/job.yaml`,
  stopLoad: (job) => `${K} delete job ${job || '<job de carga>'}`,
  scale: (replicas) => `${K} scale deployment wine-api --replicas=${replicas}`,
  setHpa: (enabled) => (enabled ? 'kubectl apply -f k8s/hpa/hpa.yaml' : `${K} delete hpa wine-api`),
};

export function createMonitorClient({ fetchImpl = (...a) => fetch(...a), onTrace = () => {}, origin = '', base = '/monitor' } = {}) {
  async function call(method, path, body, meta, timeoutMs = 10000) {
    const record = await timedRequest({ fetchImpl, origin, method, path: `${base}${path}`, body, timeoutMs });
    onTrace({
      kind: meta.kind,
      title: meta.title,
      poll: meta.poll,
      intervalSeconds: meta.intervalSeconds,
      http: {
        method, path: record.path, body, status: record.status, ms: record.ms, error: record.error,
        curl: record.curl, detail: record.status >= 400 ? record.data?.detail : undefined,
      },
      k8s: record.data?.trace ?? [],
    });
    if (record.error || record.status < 200 || record.status > 299) throw toMonitorError(record);
    return record.data;
  }

  return {
    status: (meta = {}) => call('GET', '/status', undefined, { kind: 'read', title: 'Estado del clúster', ...meta }, meta.poll ? 2500 : 10000),
    events: (meta = {}) => call('GET', '/events', undefined, { kind: 'read', title: 'Eventos', ...meta }, meta.poll ? 2500 : 10000),
    startLoad: (params) => call('POST', '/load', params, { kind: 'action', title: 'Iniciar carga' }),
    stopLoad: () => call('DELETE', '/load', undefined, { kind: 'action', title: 'Detener carga' }),
    deletePod: (name) => call('DELETE', `/pods/${encodeURIComponent(name)}`, undefined, { kind: 'action', title: `Eliminar pod ${name}` }),
    setHpa: (enabled) => call('PUT', '/hpa', { enabled }, { kind: 'action', title: enabled ? 'Encender HPA' : 'Apagar HPA' }),
    scale: (replicas) => call('PUT', '/scale', { replicas }, { kind: 'action', title: `Escalar a ${replicas} réplicas` }),
  };
}
