// fttune, part of the page
// A table drawn as lines and as a surface, and a one-row table's curve whose points can be pulled.

import { $, app, BLUES_RGB, decimalsNeeded, esc, fmt, isDark, niceTicks, rampAt, sized, valueAt, withUnit } from './core.js';
import { hideTooltip, renderTable } from './tables.js';
import { afterEdit, sendEdit } from './editing.js';

/** A colour for one of several lines in order: a step of the ramp that still stands out from the surface. */
export function ordinalColour(share, dark) {
  const index = dark ? 10 - share * 10 : 3 + share * 9;
  const i = Math.min(BLUES_RGB.length - 2, Math.floor(index)), f = index - i;
  return BLUES_RGB[i].map((channel, k) => Math.round(channel + (BLUES_RGB[i + 1][k] - channel) * f));
}

/** The table as lines over its column axis, breakpoints at their true spacing: one line per row. */
export function renderLines(shape, table, low, high) {
  const svg = $('curve');
  const many = shape.rows.length > 1, dark = isDark();
  const width = Math.max(320, svg.clientWidth), height = many ? Math.max(260, svg.clientHeight || 440) : app.card ? 170 : 240;   // (lower among others on a page)
  const margin = { left: 56, right: 18, top: 14, bottom: 28 };
  const xs = shape.columns;
  const { ticks, decimals } = niceTicks(low, high, many ? 6 : 4);
  const y0 = ticks[0], y1 = ticks[ticks.length - 1];
  const x0 = xs[0], x1 = xs[xs.length - 1] === xs[0] ? xs[0] + 1 : xs[xs.length - 1];
  const px = (value) => margin.left + (width - margin.left - margin.right) * (value - x0) / (x1 - x0);
  const py = (value) => height - margin.bottom - (height - margin.top - margin.bottom) * (value - y0) / (y1 - y0);
  const valueAt = (y) => y0 + (height - margin.bottom - y) * (y1 - y0) / (height - margin.top - margin.bottom);
  app.chart = { px, py, valueAt, x0, x1, top: margin.top, bottom: height - margin.bottom };
  const columnDecimals = decimalsNeeded(xs);
  let out = '';
  for (const tick of ticks) {
    out += `<line class="${tick === y0 ? 'baseline' : 'gridline'}" x1="${margin.left}" x2="${width - margin.right}" y1="${py(tick)}" y2="${py(tick)}"></line>`;
    out += `<text class="tick" x="${margin.left - 8}" y="${py(tick) + 4}" text-anchor="end">${fmt(tick, decimals)}</text>`;
  }
  let labelled = -Infinity;
  xs.forEach((value) => {
    if (px(value) - labelled < 44) return;             // a label here would run into the previous one
    labelled = px(value);
    out += `<text class="tick" x="${px(value)}" y="${height - 8}" text-anchor="middle">${fmt(value, columnDecimals)}</text>`;
  });
  shape.rows.forEach((_, r) => {
    const colour = many ? ` style="stroke:rgb(${ordinalColour(r / (shape.rows.length - 1), dark).join(',')})"` : '';
    out += `<polyline class="line" data-line="${r}"${colour} points="${xs.map((value, c) => `${px(value)},${py(shape.cell(r, c))}`).join(' ')}"></polyline>`;
  });
  if (!many) {
    xs.forEach((value, c) => { out += `<circle class="dot" data-c="${c}" cx="${px(value)}" cy="${py(shape.cell(0, c))}" r="4"></circle>`; });
    xs.forEach((value, c) => {                          // hover targets: the strip of the chart nearest each point
      const left = c === 0 ? margin.left : (px(xs[c - 1]) + px(value)) / 2;
      const right = c === xs.length - 1 ? width - margin.right : (px(value) + px(xs[c + 1])) / 2;
      out += `<rect class="hit" data-r="0" data-c="${c}" x="${left}" y="${margin.top}" width="${Math.max(1, right - left)}" height="${height - margin.top - margin.bottom}"></rect>`;
    });
  } else {
    out += `<circle class="dot" id="lines-dot" r="4" visibility="hidden"></circle>`;
    out += `<g id="lines-now" visibility="hidden"><line class="now-line" y1="${margin.top}" y2="${height - margin.bottom}"></line><circle class="now-halo" r="7"></circle><circle class="now" r="7"></circle></g>`;
    out += `<rect class="hit" id="lines-hit" x="${margin.left}" y="${margin.top}" width="${width - margin.left - margin.right}" height="${height - margin.top - margin.bottom}"></rect>`;
  }
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.innerHTML = out;
}

// ---- a one-row table drawn as a curve: its points can be pulled up and down ----------------------------

export const pull = { at: null };      // while a point is held: which column, the value it had, the value it has now

export function pullStart(event) {
  const table = app.table, chart = app.chart;
  if (event.button !== 0 || !table || table.rows.length !== 1 || !chart || !app.info.edit.can) return;
  const held = event.target.closest('.hit[data-c], .dot[data-c]');
  if (!held) return;
  event.preventDefault();
  const c = Number(held.dataset.c);
  pull.at = { c, was: table.cells[0][c], now: table.cells[0][c] };
  pullMove(event);
}

export function pullMove(event) {
  const at = pull.at, chart = app.chart, table = app.table, shape = app.shape;
  if (!at || !chart || !table || !shape) return;
  const box = $('curve').getBoundingClientRect();
  // a little beyond the chart's own range can be reached; the chart is drawn to the new range once the point is let go
  const y = Math.min(chart.bottom + 14, Math.max(chart.top - 14, event.clientY - box.top));
  at.now = Number(chart.valueAt(y).toFixed(table.decimals));        // only values the unit can hold
  const dot = $('curve').querySelector(`.dot[data-c="${at.c}"]`), line = $('curve').querySelector('.line');
  if (dot) dot.setAttribute('cy', chart.py(at.now));
  if (line) line.setAttribute('points', shape.columns.map((column, c) => `${chart.px(column)},${chart.py(c === at.c ? at.now : shape.cell(0, c))}`).join(' '));
  const cell = $('grid').querySelector(`td[data-r="0"][data-c="${at.c}"]`);
  if (cell) cell.textContent = fmt(at.now, table.decimals);
  const tip = $('tooltip');
  tip.innerHTML = `<span class="where">${esc(withUnit(fmt(shape.columns[at.c], decimalsNeeded(shape.columns)), shape.columnUnit))}</span><br>` +
    `<b>${esc(withUnit(fmt(at.now, table.decimals), table.value_unit))}</b>`;
  tip.hidden = false;
  const size = tip.getBoundingClientRect();
  tip.style.left = `${Math.max(8, Math.min(window.innerWidth - size.width - 8, event.clientX + 14))}px`;
  tip.style.top = `${Math.max(8, event.clientY - size.height - 12)}px`;
}

/** The point is let go: the value it was pulled to is kept (or, with Escape, the pull is forgotten). */
export async function pullEnd(keep) {
  const at = pull.at;
  if (!at) return;
  pull.at = null;
  hideTooltip();
  if (keep && at.now !== at.was &&
      await sendEdit('cell', { parameter: app.table.parameter, row: 0, column: at.c, value: at.now })) {
    await afterEdit();
    return;
  }
  renderTable();                                             // drawn again as the tune holds it
}

// the table as a surface in space; drag to turn it
export const surface = { yaw: -0.7, pitch: 0.6, drag: null };

export function drawSurface() {
  const table = app.table, shape = app.shape, canvas = $('surface');
  if (!table || !shape || canvas.hidden) return;
  const { ctx, width, height } = sized(canvas);
  const rows = shape.rows, columns = shape.columns, low = app.low, high = app.high, dark = isDark(), colours = app.colours;
  if (rows.length < 2 || columns.length < 2) return;
  const span = (axis) => (axis[axis.length - 1] - axis[0]) || 1;
  const nx = (value) => (value - columns[0]) / span(columns) - 0.5;
  const ny = (value) => (value - rows[0]) / span(rows) - 0.5;
  const nz = (value) => (high === low ? 0 : ((value - low) / (high - low) - 0.5) * 0.62);
  const cosY = Math.cos(surface.yaw), sinY = Math.sin(surface.yaw), cosP = Math.cos(surface.pitch), sinP = Math.sin(surface.pitch);
  const scale = Math.min(width * 0.44, height * 0.72);
  const project = (x, y, z) => {
    const rx = x * cosY - y * sinY, ry = x * sinY + y * cosY;
    return [width / 2 + rx * scale, height / 2 - 6 + (ry * sinP - z * cosP) * scale, ry];       // the third is nearness
  };
  // the floor it stands on, and what runs along its edges
  const floor = nz(low) - 0.02;
  const corners = [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]].map(([x, y]) => project(x, y, floor));
  ctx.strokeStyle = colours.axis;
  ctx.lineWidth = 1;
  ctx.beginPath();
  corners.forEach((point, i) => (i ? ctx.lineTo(point[0], point[1]) : ctx.moveTo(point[0], point[1])));
  ctx.closePath();
  ctx.stroke();
  // the four corners of the floor say which row and column they stand for
  ctx.fillStyle = colours.muted;
  ctx.font = '11px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.textBaseline = 'middle';
  const columnDecimals = decimalsNeeded(columns), rowDecimals = decimalsNeeded(rows);
  [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]].forEach(([x, y], i) => {
    const row = withUnit(fmt(y < 0 ? rows[0] : rows[rows.length - 1], rowDecimals), shape.rowUnit);
    const column = withUnit(fmt(x < 0 ? columns[0] : columns[columns.length - 1], columnDecimals), shape.columnUnit);
    const right = corners[i][0] > width / 2, below = corners[i][1] > height / 2;
    ctx.textAlign = right ? 'left' : 'right';
    ctx.fillText(`${row} \u00b7 ${column}`, corners[i][0] + (right ? 8 : -8), corners[i][1] + (below ? 12 : -10));
  });
  // the surface: every cell-to-cell patch, the far ones first
  const points = rows.map((row, r) => columns.map((column, c) => project(nx(column), ny(row), nz(shape.cell(r, c)))));
  const patches = [];
  for (let r = 0; r < rows.length - 1; r += 1) {
    for (let c = 0; c < columns.length - 1; c += 1) {
      const quad = [points[r][c], points[r][c + 1], points[r + 1][c + 1], points[r + 1][c]];
      const value = (shape.cell(r, c) + shape.cell(r, c + 1) + shape.cell(r + 1, c + 1) + shape.cell(r + 1, c)) / 4;
      patches.push({ quad, value, near: (quad[0][2] + quad[1][2] + quad[2][2] + quad[3][2]) / 4 });
    }
  }
  patches.sort((a, b) => a.near - b.near);
  ctx.lineJoin = 'round';
  ctx.strokeStyle = colours.surface;
  for (const patch of patches) {
    ctx.beginPath();
    patch.quad.forEach((point, i) => (i ? ctx.lineTo(point[0], point[1]) : ctx.moveTo(point[0], point[1])));
    ctx.closePath();
    ctx.fillStyle = `rgb(${rampAt(high === low ? 0 : (patch.value - low) / (high - low)).join(',')})`;
    ctx.fill();
    ctx.stroke();
  }
  // where the engine is now
  const now = app.now;
  if (now) {
    const clamp = (value, axis) => Math.min(axis[axis.length - 1], Math.max(axis[0], value));
    const [x, y] = project(nx(clamp(now.columnValue, columns)), ny(clamp(now.rowValue, rows)), nz(now.value));
    for (const [colour, line] of [[colours.surface, 7], [colours.now, 3]]) {
      ctx.beginPath();
      ctx.arc(x, y, 7, 0, Math.PI * 2);
      ctx.strokeStyle = colour;
      ctx.lineWidth = line;
      ctx.stroke();
    }
  }
}
