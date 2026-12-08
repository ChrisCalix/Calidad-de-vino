// Gráficas con Chart.js (cargado desde el CDN como global). Si el CDN no carga, la
// interfaz sigue funcionando sin gráficas.

import { formatClock } from './model.js';

const available = () => typeof window.Chart !== 'undefined';

function unavailable(canvas) {
  canvas.parentElement.innerHTML = '<p class="text-muted small">Gráfica no disponible: no se pudo cargar Chart.js desde el CDN.</p>';
  return { update() {} };
}

/** Barras: peticiones atendidas por cada pod. */
export function createDistributionChart(canvas) {
  if (!available()) return unavailable(canvas);
  const chart = new window.Chart(canvas, {
    type: 'bar',
    data: { labels: [], datasets: [{ label: 'Peticiones atendidas', data: [], backgroundColor: [] }] },
    options: {
      animation: false, maintainAspectRatio: false, indexAxis: 'y',
      plugins: { legend: { display: false } },
      scales: { x: { beginAtZero: true, ticks: { precision: 0 } } },
    },
  });
  return {
    update(summary, colorOf) {
      chart.data.labels = summary.pods.map((pod) => `${pod} (${summary.share[pod].toFixed(1)} %)`);
      chart.data.datasets[0].data = summary.pods.map((pod) => summary.byPod[pod]);
      chart.data.datasets[0].backgroundColor = summary.pods.map(colorOf);
      chart.update();
    },
  };
}

// Líneas verticales al iniciar y al terminar la carga.
const marksPlugin = {
  id: 'loadMarks',
  afterDatasetsDraw(chart, _args, options) {
    const { ctx, chartArea, scales } = chart;
    for (const mark of options.marks || []) {
      const x = scales.x.getPixelForValue(mark.t);
      if (x < chartArea.left || x > chartArea.right) continue;
      ctx.save();
      ctx.strokeStyle = mark.start ? '#c0392b' : '#27ae60';
      ctx.setLineDash([5, 4]);
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(x, chartArea.top);
      ctx.lineTo(x, chartArea.bottom);
      ctx.stroke();
      ctx.fillStyle = ctx.strokeStyle;
      ctx.font = '11px sans-serif';
      ctx.fillText(mark.label, Math.min(x + 4, chartArea.right - 70), chartArea.top + 11);
      ctx.restore();
    }
  },
};

/** Réplicas actuales y deseadas (escalones) y CPU media con la línea del objetivo. */
export function createHpaChart(canvas) {
  if (!available()) return unavailable(canvas);
  const line = (label, color, axis, extra = {}) => ({
    label, data: [], borderColor: color, backgroundColor: color, yAxisID: axis,
    pointRadius: 0, borderWidth: 2, spanGaps: false, ...extra,
  });
  const chart = new window.Chart(canvas, {
    type: 'line',
    data: {
      datasets: [
        line('Réplicas actuales', '#7b1e3a', 'y', { stepped: true }),
        line('Réplicas deseadas', '#e59866', 'y', { stepped: true, borderDash: [6, 4] }),
        line('CPU media (%)', '#1f77b4', 'y2', { tension: 0.2 }),
        line('Objetivo de CPU (%)', '#85c1e9', 'y2', { borderDash: [3, 3], borderWidth: 1.5 }),
      ],
    },
    options: {
      animation: false, maintainAspectRatio: false, parsing: false,
      interaction: { mode: 'nearest', axis: 'x', intersect: false },
      plugins: {
        legend: { position: 'bottom' },
        loadMarks: { marks: [] },
        tooltip: { callbacks: { title: (items) => formatClock(items[0].parsed.x) } },
      },
      scales: {
        x: { type: 'linear', ticks: { callback: (value) => formatClock(value), maxTicksLimit: 10 } },
        y: { position: 'left', beginAtZero: true, suggestedMax: 4, ticks: { precision: 0 }, title: { display: true, text: 'Réplicas' } },
        y2: { position: 'right', beginAtZero: true, suggestedMax: 100, grid: { drawOnChartArea: false }, title: { display: true, text: 'CPU %' } },
      },
    },
    plugins: [marksPlugin],
  });
  return {
    update(history) {
      const series = (key) => history.samples.map((s) => ({ x: s.t, y: s[key] }));
      chart.data.datasets[0].data = series('current');
      chart.data.datasets[1].data = series('desired');
      chart.data.datasets[2].data = series('cpu');
      chart.data.datasets[3].data = series('target');
      chart.options.plugins.loadMarks.marks = history.marks;
      const last = history.samples.at(-1)?.t ?? Date.now();
      const first = history.samples[0]?.t ?? last;
      // Al menos 5 minutos de ancho para que los primeros puntos no ocupen toda la gráfica.
      chart.options.scales.x.min = first;
      chart.options.scales.x.max = Math.max(last, first + 5 * 60 * 1000);
      chart.update('none');
    },
  };
}
