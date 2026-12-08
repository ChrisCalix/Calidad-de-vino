// Adaptador de la API de predicción. Es el ÚNICO módulo que conoce /api y la forma de los
// errores de FastAPI. Cada petición que pasa por aquí se publica en la consola (onTrace).

import { timedRequest } from './http.js';

export class ApiError extends Error {
  /** kind: 'network' | 'down' | 'no_model' | 'validation' | 'http' */
  constructor(kind, status, message, fields = []) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.fields = fields;
  }
}

/** Convierte una respuesta que no es 2xx en un ApiError con un mensaje legible. */
export function toApiError(record) {
  const { status, data, error } = record;
  if (error) return new ApiError('network', 0, `No se pudo contactar con la API (${error}).`);
  const detail = data?.detail;
  if (status === 422 && Array.isArray(detail)) {
    // FastAPI: [{loc: ["body", "records", 0, "alcohol"], msg: "..."}]
    const fields = detail.map((item) => ({ field: String(item.loc?.at(-1) ?? ''), message: item.msg }));
    const text = fields.map((f) => `${f.field}: ${f.message}`).join('; ');
    return new ApiError('validation', 422, `La API rechazó los datos (422): ${text}`, fields);
  }
  if (status === 503) {
    return new ApiError('no_model', 503, `La API está viva pero sin modelo cargado (503): ${detail ?? 'sin detalle'}`);
  }
  if (status === 502 || status === 504) {
    return new ApiError('down', status, `La API no responde (${status}): ningún pod de wine-api atendió la petición.`);
  }
  return new ApiError('http', status, `La API respondió ${status}: ${typeof detail === 'string' ? detail : 'error inesperado'}`);
}

export function createApiClient({ fetchImpl = (...a) => fetch(...a), onTrace = () => {}, origin = '', base = '/api' } = {}) {
  async function call(method, path, body, meta, timeoutMs) {
    const record = await timedRequest({ fetchImpl, origin, method, path: `${base}${path}`, body, timeoutMs });
    const served = record.data?.served_by ?? null;
    onTrace({
      kind: meta.kind,
      title: meta.title,
      poll: meta.poll,
      group: meta.group,
      intervalSeconds: meta.intervalSeconds,
      http: {
        method, path: record.path, body, status: record.status, ms: record.ms, error: record.error,
        served_by: served, curl: record.curl,
        response: meta.group ? undefined : record.data,
      },
      // La API de predicción no llama a Kubernetes: nginx abre una conexión al Service
      // wine-api y kube-proxy elige el pod.
      k8s: [],
    });
    if (record.error || record.status < 200 || record.status > 299) {
      const error = toApiError(record);
      error.ms = record.ms;
      throw error;
    }
    return { ...record.data, ms: record.ms, status: record.status };
  }

  return {
    /** POST /predict con un registro. meta.group agrupa las peticiones de una prueba. */
    predict(record, meta = {}) {
      return call('POST', '/predict', { records: [record] },
        { kind: 'prediction', title: 'Predicción', ...meta }, meta.timeoutMs ?? 10000);
    },
    /** GET /model-info: versión, alias y pod que responde. */
    modelInfo(meta = {}) {
      return call('GET', '/model-info', undefined,
        { kind: 'read', title: 'Versión del modelo', ...meta }, meta.poll ? 2500 : 10000);
    },
  };
}
