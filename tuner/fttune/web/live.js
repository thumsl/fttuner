// fttune, part of the page
// The live data view: a tile per channel with its trace, and the list for asking for more channels.

import { $, api, app, esc, fmt, HISTORY } from './core.js';
import { paintNumbers, refresh } from './connection.js';
import { TAGS } from './tables.js';
import { matches } from './search.js';

export function record(frame) {
  if (frame.age == null || frame.age > 0.5) return;       // nothing new arrived: do not draw it as if it had
  for (const [id, value] of Object.entries(frame.values)) {
    let kept = app.history.get(id);
    if (!kept) {
      kept = { values: new Float32Array(HISTORY), count: 0, next: 0, low: value, high: value };
      app.history.set(id, kept);
    }
    kept.values[kept.next] = value;
    kept.next = (kept.next + 1) % HISTORY;
    kept.count = Math.min(HISTORY, kept.count + 1);
    if (value < kept.low) kept.low = value;
    if (value > kept.high) kept.high = value;
  }
}

export function buildTiles() {
  const box = $('channels');
  const info = app.info;
  const filter = $('live-search').value.trim().toLowerCase();
  const watched = info && info.connected ? info.watching : [];
  const shown = watched.filter((channel) => matches(filter, [channel.label, channel.key], channel.hidden ? ['extra'] : []))
    .sort((a, b) => a.group - b.group || a.order - b.order || a.id - b.id);
  box.innerHTML = shown.map((channel) => `<div class="tile" title="${esc(channel.key)}, channel ${channel.id}">
    <div class="label">${esc(channel.label)}${channel.hidden ? TAGS.extra : ''}</div>
    <div class="value"><span class="number">–</span><span class="unit">${esc(channel.unit)}</span></div>
    <div class="range">&nbsp;</div><canvas></canvas></div>`).join('');
  app.tiles = shown.map((channel, i) => {
    const node = box.children[i];
    return { channel, number: node.querySelector('.number'), range: node.querySelector('.range'), canvas: node.querySelector('canvas'), text: '', span: '' };
  });
  const sub = $('live-sub');
  if (!info || !info.connected) {
    sub.textContent = info && info.source === 'file' ? 'A map file has no live values. Connect a unit to see them.' : 'No unit is connected.';
  } else {
    const hidden = watched.length - shown.length;
    sub.textContent = `${watched.length} values the ${info.source === 'demo' ? 'simulated unit' : 'unit'} is sending` +
      (hidden ? `, ${shown.length} shown` : '') + '. Lowest and highest are since this page was opened.';
  }
  $('live-add').hidden = !info || !info.connected;
}

export function drawSpark(canvas, kept) {
  const width = canvas.clientWidth, height = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  if (!width || !height) return;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  if (!kept || kept.count < 2) return;
  let low = Infinity, high = -Infinity;
  const at = (i) => kept.values[(kept.next - kept.count + i + HISTORY * 2) % HISTORY];
  for (let i = 0; i < kept.count; i += 1) { const value = at(i); if (value < low) low = value; if (value > high) high = value; }
  const pad = 4, right = width - pad - 1;
  const x = (i) => right - (kept.count - 1 - i) * (right - pad) / (HISTORY - 1);
  const y = (value) => (high === low ? height / 2 : height - pad - (height - 2 * pad) * (value - low) / (high - low));
  ctx.beginPath();
  for (let i = 0; i < kept.count; i += 1) { if (i === 0) ctx.moveTo(x(i), y(at(i))); else ctx.lineTo(x(i), y(at(i))); }
  ctx.strokeStyle = app.colours.line;
  ctx.lineWidth = 1.5;
  ctx.lineJoin = ctx.lineCap = 'round';
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(x(kept.count - 1), y(at(kept.count - 1)), 3, 0, Math.PI * 2);
  ctx.fillStyle = app.colours.mark;
  ctx.fill();
  ctx.strokeStyle = app.colours.surface;
  ctx.lineWidth = 1.5;
  ctx.stroke();
}

export function paintTiles(withSparks) {
  paintNumbers(app.tiles);
  for (const tile of app.tiles) {
    const kept = app.history.get(String(tile.channel.id));
    if (kept) {
      const low = fmt(kept.low, tile.channel.decimals), high = fmt(kept.high, tile.channel.decimals);
      const span = low === high ? '\u00a0' : `${low} to ${high}`;      // a value that never moved has no range worth showing
      if (span !== tile.span) { tile.span = span; tile.range.textContent = span; }
    }
    if (withSparks) drawSpark(tile.canvas, kept);
  }
}

// choosing more channels than the standard ones

export function renderPicker() {
  const filter = $('picker-search').value.trim().toLowerCase();
  const standard = new Set(app.standard || []), watched = new Set(app.info.watching.map((channel) => channel.id));
  const rows = [...app.channels.values()]
    .filter((channel) => matches(filter, [channel.label, channel.key], channel.hidden ? ['extra'] : []))
    .sort((a, b) => Number(standard.has(b.id)) - Number(standard.has(a.id)) || a.label.localeCompare(b.label));
  $('picker-list').innerHTML = rows.map((channel) => `<label title="${esc(channel.key)}, channel ${channel.id}">
    <input type="checkbox" value="${channel.id}"${watched.has(channel.id) ? ' checked' : ''}${standard.has(channel.id) ? ' disabled' : ''}>
    <span class="name">${esc(channel.label)}${channel.hidden ? TAGS.extra : ''}</span><span class="more">${standard.has(channel.id) ? 'always sent' : esc(channel.unit)}</span></label>`).join('') ||
    '<p class="sub" style="padding:12px 8px">No channel matches.</p>';
}

export async function pickerChanged() {
  const standard = new Set(app.standard || []);
  const now = new Set(app.info.watching.map((channel) => channel.id).filter((id) => !standard.has(id)));
  for (const box of $('picker-list').querySelectorAll('input:not(:disabled)')) {
    if (box.checked) now.add(Number(box.value)); else now.delete(Number(box.value));
  }
  try {
    await api('/api/watch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: [...now] }) });
  } catch { /* the state shown stays what the app says it is */ }
  await refresh();
}

export function renderDebug() {
  if (!$('debug').closest('details').open) return;
  const info = app.info || {}, frame = app.frame || {};
  $('debug').textContent = JSON.stringify({
    source: info.source, connected: info.connected, problem: info.problem, unit: info.unit, map: info.map,
    live: { values: Object.keys(frame.values || {}).length, updates_per_second: frame.rate, seconds_since_last: frame.age, map_slot_in_use: frame.slot },
    tables: (info.tables || []).length,
  }, null, 2);
}

// ---- logs ------------------------------------------------------------------------------------------

/** The list of every channel, to tick more of them; optionally already narrowed to some words. */
export async function openPicker(search = '') {
  if (!app.standard) app.standard = (await api('/api/state')).standard || [];
  $('picker').hidden = false;
  $('picker-search').value = search;
  renderPicker();
  $('picker-search').focus();
}

// ---- the loop that draws live values -------------------------------------------------------------
