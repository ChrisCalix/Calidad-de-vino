// Petición HTTP medida. Solo la usan apiClient.js y monitorClient.js: son ellos quienes
// conocen las rutas y quienes publican cada petición en la consola.

const shellQuote = (text) => `'${String(text).replaceAll("'", "'\\''")}'`;

/** El curl equivalente a una petición, listo para copiar. */
export function curlOf(origin, method, path, body) {
  const parts = ['curl', '-s'];
  if (method !== 'GET') parts.push('-X', method);
  parts.push(shellQuote(`${origin}${path}`));
  if (body !== undefined) parts.push('-H', shellQuote('Content-Type: application/json'), '-d', shellQuote(JSON.stringify(body)));
  return parts.join(' ');
}

/**
 * Hace la petición y devuelve siempre un registro {method, path, body, status, ms, data,
 * error, curl}; no lanza. status 0 = no hubo respuesta (red caída o tiempo agotado).
 */
export async function timedRequest({ fetchImpl, origin, method, path, body, timeoutMs = 10000 }) {
  const record = { method, path, body, status: 0, ms: 0, data: null, error: null, curl: curlOf(origin, method, path, body) };
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const start = performance.now();
  try {
    const response = await fetchImpl(path, {
      method,
      headers: body === undefined ? { Accept: 'application/json' } : { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
      cache: 'no-store',
    });
    record.status = response.status;
    const text = await response.text();
    try {
      record.data = text ? JSON.parse(text) : null;
    } catch {
      record.data = null;
      record.raw = text.slice(0, 200);
    }
  } catch (error) {
    record.error = error?.name === 'AbortError'
      ? `sin respuesta en ${timeoutMs / 1000} s`
      : `error de red: ${error?.message || error}`;
  } finally {
    clearTimeout(timer);
    record.ms = Math.round(performance.now() - start);
  }
  return record;
}
