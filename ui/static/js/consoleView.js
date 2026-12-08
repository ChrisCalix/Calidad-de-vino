// Vista de la consola de ejecución: pinta las entradas de model.ConsoleLog.

import { $, esc, copyText, downloadJson } from './dom.js';
import { CONSOLE_KINDS, entryClass, formatClock, kubectlOf, statusClass } from './model.js';

const NO_K8S_NOTE = 'Ninguna: nginx abre una conexión nueva al Service wine-api y kube-proxy elige el pod.';

const copyButton = (text, label = 'copiar') => `<button class="c-copy" data-copy="${esc(text)}">${label}</button>`;

function bodySummary(body) {
  if (body === undefined) return '';
  const text = JSON.stringify(body);
  return text.length > 110 ? `${text.slice(0, 110)}…` : text;
}

function statusText(http) {
  return http.error ? `✗ ${http.error}` : String(http.status);
}

function httpLine(http, kind) {
  const cls = `c-${entryClass(kind, http.status, http.error)}`;
  const pod = http.served_by ? ` · respondió <span class="c-pod">${esc(http.served_by)}</span>` : '';
  const detail = http.detail ? `<div class="c-note ${cls}">${esc(typeof http.detail === 'string' ? http.detail : JSON.stringify(http.detail))}</div>` : '';
  return `<div class="c-row"><code><span class="${cls}">${esc(http.method)} ${esc(http.path)}</span> `
    + `<span class="c-dim">${esc(bodySummary(http.body))}</span> → <span class="${cls}">${esc(statusText(http))}</span> en ${http.ms} ms${pod}</code>`
    + `${copyButton(http.curl, 'copiar curl')}</div>${detail}`;
}

function k8sLines(trace, failedAction) {
  if (!trace.length) return `<div class="c-note">${NO_K8S_NOTE}</div>`;
  return trace.map((call) => {
    // En una acción que falló, la llamada que la hizo fallar va en rojo aunque sea un 4xx.
    const base = statusClass(call.status, call.status === 0);
    const cls = `c-${failedAction && base === 'warn' ? 'err' : base}`;
    const error = call.error ? ` · ${esc(call.error)}` : '';
    return `<div class="c-row"><code><span class="${cls}">${esc(call.verb)} ${esc(call.path)} → ${call.status || 'sin conexión'}</span> en ${call.duration_ms} ms<span class="${cls}">${error}</span></code></div>`;
  }).join('');
}

function kubectlLines(trace) {
  const commands = kubectlOf(trace);
  if (!commands.length) return '<div class="c-note">Ninguno: esta petición no toca la API de Kubernetes.</div>';
  return commands.map((command) => `<div class="c-row"><code class="c-ok">${esc(command)}</code>${copyButton(command)}</div>`).join('');
}

function threeLevels(entry) {
  const failedAction = entryClass(entry.kind, entry.http.status, entry.http.error) === 'err';
  return `<div class="c-level">1 · HTTP del navegador</div>${httpLine(entry.http, entry.kind)}`
    + `<div class="c-level">2 · Llamadas a la API de Kubernetes (wine-monitor)</div>${k8sLines(entry.k8s, entry.kind === 'action' && failedAction)}`
    + `<div class="c-level">3 · Comando kubectl equivalente</div>${kubectlLines(entry.k8s)}`;
}

function groupDetail(entry) {
  const rows = entry.details.slice(-200).map((d) => {
    const cls = `c-${statusClass(d.status, d.error)}`;
    return `<div class="c-row"><code><span class="c-dim">${formatClock(d.time)}</span> <span class="${cls}">${d.error ? `✗ ${esc(d.error)}` : d.status}</span> ${d.ms} ms <span class="c-pod">${esc(d.served_by || '')}</span></code></div>`;
  }).join('');
  const hidden = entry.total - Math.min(entry.details.length, 200);
  return `<div class="c-level">1 · HTTP del navegador (cada petición del lote es igual a esta)</div>${httpLine(entry.sample, entry.kind)}`
    + `<div class="c-level">2 · Llamadas a la API de Kubernetes</div><div class="c-note">${NO_K8S_NOTE}</div>`
    + `<div class="c-level">Detalle${hidden > 0 ? ` (últimas 200 de ${entry.total})` : ''}</div>${rows}`;
}

function summary(entry, log) {
  if (entry.type === 'poll') {
    const { http } = entry;
    const cls = `c-${statusClass(http.status, http.error)}`;
    const bad = entry.k8s.filter((call) => statusClass(call.status, call.status === 0) !== 'ok').length;
    const calls = entry.k8s.length ? ` · ${entry.k8s.length} llamadas a Kubernetes${bad ? ` (<span class="c-err">${bad} con error</span>)` : ''}` : '';
    const failures = entry.failures ? ` · <span class="c-err">${entry.failures} fallidas</span>` : '';
    return `${esc(http.method)} ${esc(http.path)} · cada ${entry.intervalSeconds} s · última <span class="${cls}">${esc(statusText(http))}</span> en ${http.ms} ms${calls} · ×${entry.count}${failures}`;
  }
  if (entry.type === 'group') {
    const cls = `c-${log.severity(entry)}`;
    const pods = Object.entries(entry.byPod).sort().map(([pod, n]) => `<span class="c-pod">${esc(pod)}</span>: ${n}`).join(' · ');
    const codes = Object.entries(entry.byCode).map(([code, n]) => `${code === 'red' ? 'sin respuesta' : code}: ${n}`).join(' · ');
    return `${esc(entry.title)} · <span class="${cls}">${entry.total} peticiones</span> · ${pods || 'ningún pod'} · <span class="${cls}">${codes}</span>`;
  }
  const { http } = entry;
  const cls = `c-${entryClass(entry.kind, http.status, http.error)}`;
  const pod = http.served_by ? ` · <span class="c-pod">${esc(http.served_by)}</span>` : '';
  const calls = entry.k8s.length ? ` · ${entry.k8s.length} llamada(s) a Kubernetes` : '';
  return `${esc(entry.title)} · <span class="${cls}">${esc(http.method)} ${esc(http.path)} → ${esc(statusText(http))}</span> · ${http.ms} ms${pod}${calls}`;
}

export function createConsoleView(log, { exportSession }) {
  const root = $('#console');
  const list = $('#console-list');
  const expanded = new Set();
  const filters = { prediction: true, read: true, action: true };

  function entryHtml(entry) {
    const open = expanded.has(entry.id);
    const detail = open ? `<div class="c-detail">${entry.type === 'group' ? groupDetail(entry) : threeLevels(entry)}</div>` : '';
    return `<div class="c-line" data-toggle="${entry.id}"><span class="c-caret">${open ? '▾' : '▸'}</span>`
      + `<span class="c-time">${formatClock(entry.time)}</span><span class="c-kind">${CONSOLE_KINDS[entry.kind]}</span>`
      + `<span class="c-summary">${summary(entry, log)}</span></div>${detail}`;
  }

  function renderAll() {
    const entries = log.visible(filters);
    list.innerHTML = entries.length
      ? entries.map((entry) => `<div class="c-entry" data-id="${entry.id}">${entryHtml(entry)}</div>`).join('')
      : '<div class="console-empty">Sin entradas. Cada acción de la interfaz aparecerá aquí con lo que se ejecutó por debajo.</div>';
  }

  function renderEntry(entry) {
    if (!entry) return renderAll();
    if (filters[entry.kind] === false) return undefined;
    const node = list.querySelector(`[data-id="${entry.id}"]`);
    if (node) {
      node.innerHTML = entryHtml(entry);
      return undefined;
    }
    list.querySelector('.console-empty')?.remove();
    const pinned = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
    list.insertAdjacentHTML('beforeend', `<div class="c-entry" data-id="${entry.id}">${entryHtml(entry)}</div>`);
    if (list.children.length > 450) renderAll();
    if (pinned) list.scrollTop = list.scrollHeight;
    return undefined;
  }

  log.subscribe(renderEntry);
  renderAll();

  list.addEventListener('click', (event) => {
    const copy = event.target.closest('.c-copy');
    if (copy) {
      copyText(copy.dataset.copy);
      const label = copy.textContent;
      copy.textContent = 'copiado ✓';
      setTimeout(() => { copy.textContent = label; }, 1200);
      return;
    }
    const line = event.target.closest('.c-line');
    if (!line) return;
    const id = Number(line.dataset.toggle);
    if (expanded.has(id)) expanded.delete(id);
    else expanded.add(id);
    const entry = log.entries.find((e) => e.id === id);
    if (entry) renderEntry(entry);
  });

  for (const box of document.querySelectorAll('.console-filter')) {
    box.addEventListener('change', () => {
      filters[box.value] = box.checked;
      renderAll();
    });
  }
  $('#console-clear').addEventListener('click', () => {
    expanded.clear();
    log.clear();
  });
  $('#console-download').addEventListener('click', () => {
    downloadJson(`wine-consola-${new Date().toISOString().replace(/[:.]/g, '-')}.json`, exportSession());
  });
  $('#console-toggle').addEventListener('click', () => {
    const collapsed = root.classList.toggle('collapsed');
    $('#console-toggle').textContent = collapsed ? '▴' : '▾';
  });

  // Redimensionar arrastrando el borde superior.
  $('#console-resize').addEventListener('pointerdown', (down) => {
    down.preventDefault();
    const startY = down.clientY;
    const startHeight = root.getBoundingClientRect().height;
    const move = (event) => {
      const height = Math.min(Math.max(startHeight + startY - event.clientY, 80), window.innerHeight * 0.75);
      document.documentElement.style.setProperty('--console-h', `${height}px`);
    };
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  });

  return { expand: (id) => { expanded.add(id); const e = log.entries.find((x) => x.id === id); if (e) renderEntry(e); } };
}
