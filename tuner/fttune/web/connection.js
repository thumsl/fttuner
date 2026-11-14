// fttune, part of the page
// What is connected: the top row, the state fetched from the app, and the engine values always in view.

import { $, api, app, esc, fmt, FRESH_S, ICONS } from './core.js';
import { buildTableList } from './tables.js';
import { paintMenu } from './menu.js';
import { buildTiles, renderDebug } from './live.js';
import { route } from './app.js';
import { refreshDash } from './dash.js';

export function liveIsFresh() {
  const frame = app.frame;
  return Boolean(frame && frame.age != null && frame.age < FRESH_S);
}

export function connection() {
  const info = app.info;
  if (app.down) {
    return { kind: 'critical', label: 'fttune is not running', facts: 'The program behind this page stopped answering. Start it again.' };
  }
  if (!info || info.source === 'none') {
    return { kind: 'idle', label: 'Nothing open', facts: 'Start fttune with a unit or a map file.' };
  }
  const map = info.map, unit = info.unit;
  // a tune file that is open: its name, and what it says it is
  const file = map ? `<b>${esc(String(map.file || '').split('/').pop() || 'a tune file')}</b> · ${esc(map.name || 'unnamed tune')} for ${esc(map.product)} · firmware ${esc(map.firmware)}` : '';
  if (info.source === 'file') return { kind: 'idle', label: 'Tune file', facts: `${file} · no unit connected` };
  if (!info.connected) {
    return { kind: 'critical', label: 'Not connected', facts: esc(info.problem || 'No unit found.') };
  }
  const fresh = liveIsFresh();
  const slot = app.frame && app.frame.slot != null ? `map ${app.frame.slot + 1} of ${unit.map_slots} in use` : `${unit.map_slots} map slots`;
  const rate = fresh ? ` · ${Math.round(app.frame.rate)} updates a second` : '';
  // with a file open beside the unit, the top row says what is looked at: the file, and that it is not what the unit holds
  const facts = info.viewing ? `${file} · a file, not the tune in the unit`
    : `<b>${esc(unit.product)}</b> · firmware ${esc(unit.firmware)} · ${slot}${rate}`;
  if (info.viewing) {
    const live = info.source === 'demo' ? 'Simulated unit' : 'Connected';
    return fresh ? { kind: info.source === 'demo' ? 'sim' : 'good', label: live, facts } : { kind: 'warning', label: `${live}, no live values`, facts };
  }
  if (info.source === 'demo') {
    return fresh
      ? { kind: 'sim', label: 'Simulated unit', facts: `${facts} · a made-up engine running ${esc(map ? map.name : 'a map')}` }
      : { kind: 'warning', label: 'Simulated unit, no live values', facts };
  }
  return fresh ? { kind: 'good', label: 'Connected', facts } : { kind: 'warning', label: 'Connected, no live values', facts };
}

export function renderConnection() {
  const now = connection();
  const state = $('conn-state');
  if (state.dataset.kind !== now.kind) {
    state.dataset.kind = now.kind;
    state.className = `state ${now.kind}`;
    state.querySelector('.icon').innerHTML = ICONS[now.kind];
  }
  const label = state.querySelector('.label');
  if (label.textContent !== now.label) label.textContent = now.label;
  const facts = $('conn-facts');
  if (facts.dataset.html !== now.facts) {
    facts.dataset.html = now.facts;
    facts.innerHTML = now.facts;
    facts.title = facts.textContent;
  }
  $('vitals').classList.toggle('stale', !liveIsFresh());
}

export async function refresh() {
  let info;
  try {
    info = await api('/api/state');
  } catch {
    app.down = true;
    renderConnection();
    return;
  }
  app.down = false;
  const unit = info.unit || {}, map = info.map || {};
  const signature = [info.source, info.connected, unit.serial, unit.map_format, map.file, map.name, info.tables.length,
    info.viewing && info.viewing.file].join('|');
  const watching = info.watching.map((channel) => channel.id).join(',');
  const changed = signature !== app.signature, rewatched = watching !== app.watching;
  app.info = info;
  app.revision = info.revision;           // what the live values say when someone else changed the unit's tune (app.js)
  app.signature = signature;
  app.watching = watching;
  if (changed) {
    const known = await api('/api/channels').catch(() => []);
    app.channels = new Map(known.map((channel) => [channel.id, channel]));
    app.history.clear();
    app.table = null;
    app.parameter = null;
    buildVitals();
    buildTableList();
    route();
  }
  if (changed || rewatched) buildTiles();
  paintMenu();
  $('tune-close').hidden = !info.viewing;
  renderConnection();
  renderDebug();
  refreshDash();
}

// ---- always in view: the engine's main values --------------------------------------------------

export function buildVitals() {
  const box = $('vitals');
  const info = app.info;
  const shown = info.connected ? info.vitals.map((id) => app.channels.get(id)).filter(Boolean) : [];
  box.hidden = shown.length === 0;
  box.innerHTML = shown.map((channel) => `<div class="vital" title="${esc(channel.label)}">
    <div class="label">${esc(channel.label)}</div>
    <div class="value"><span class="number">–</span><span class="unit">${esc(channel.unit)}</span></div></div>`).join('');
  app.vitals = shown.map((channel, i) => ({ channel, number: box.children[i].querySelector('.number'), text: '' }));
}

export function paintNumbers(items) {
  const values = app.frame ? app.frame.values : {};
  for (const item of items) {
    const text = fmt(values[item.channel.id], item.channel.decimals);
    if (text !== item.text) {
      item.text = text;
      item.number.textContent = text;
    }
  }
}

// ---- tables --------------------------------------------------------------------------------------
