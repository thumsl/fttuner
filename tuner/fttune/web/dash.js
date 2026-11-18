// fttune, part of the page
// The dash: the engine's live values as gauges, to be left running full screen on a laptop or a screen in the car.
// Several designs (dash-designs.js, dash-cars.js), all drawn on one 1600 x 900 sheet that is scaled to whatever screen there is.
// A design is drawn on two sheets, one over the other: what never moves (faces, marks, surfaces) at the back, and what
// moves (hands, digits, lamps) in front, so that a frame only ever redraws the little that changed.
//
// It shows what the unit sends and nothing else: no warning here is taken from the tune's own alert settings yet.
// The one thing it judges is the shift point, which is yours to set.

import { $, api, app, store } from './core.js';
import { t } from './i18n.js';
import { liveIsFresh } from './connection.js';
import { dash, FACE, KEYS } from './dash-kit.js';
import { MODERN } from './dash-designs.js';
import { CARS } from './dash-cars.js';
import { shownAs } from './units.js';

const DESIGNS = { ...MODERN, ...CARS };
// what each value is written with on a gauge in the units the ECU keeps it in; FACE holds it in the units it is shown in
const KEPT = Object.fromEntries(Object.entries(FACE).map(([name, face]) => [name, { unit: face.unit, lo: face.lo, hi: face.hi,
  decimals: face.decimals, middle: face.middle, label: Object.getOwnPropertyDescriptor(face, 'label') }]));

/** Put each gauge in the unit its value is shown in (units.js): its unit, range, decimals and middle. */
function inUnits() {
  dash.views = {};
  dash.shown = {};                                      // (eased towards in the units they were in: begun again)
  for (const [name, kept] of Object.entries(KEPT)) {
    const view = shownAs(kept.unit, app.info && app.info.display);
    dash.views[name] = view;
    Object.assign(FACE[name], { unit: view.unit, lo: view.value(kept.lo), hi: view.value(kept.hi), decimals: view.decimals(kept.decimals) });
    if (kept.middle !== undefined) FACE[name].middle = view.value(kept.middle);
    if (name === 'lambda') Object.defineProperty(FACE[name], 'label', view.unit === 'AFR' ? { value: 'AFR', configurable: true, writable: true } : kept.label);
  }
}


// ---- the dash itself -------------------------------------------------------------------------------

/** Draw the chosen design afresh (when it is chosen, or when the tachometer's scale changes). */
function build() {
  inUnits();
  const back = $('dash-back'), face = $('dash-face'), drawn = DESIGNS[dash.design].build();
  back.innerHTML = typeof drawn === 'string' ? '' : drawn.back;         // a design may keep everything on the one sheet
  face.innerHTML = typeof drawn === 'string' ? drawn : drawn.face;
  dash.parts = {};
  dash.texts.clear();
  for (const node of face.querySelectorAll('[id]')) dash.parts[node.id] = node;
  $('dash-designs').innerHTML = Object.entries(DESIGNS).map(([key, design], i) =>
    `<button type="button" data-design="${key}" aria-pressed="${key === dash.design}" title="${design.about ? `${design.about} ` : ''}(${i + 1})">${design.name}</button>`).join('');
  showShift();
}

function showShift() {
  $('dash-shift').textContent = `${dash.shift.toLocaleString('en-US')} rpm`;
}

/** Which channel number carries each value, for the unit that is connected. */
function findChannels() {
  const known = `${app.channels.size}:${app.signature}`;
  if (known === dash.known) return;
  dash.known = known;
  dash.ids = {};
  const byKey = new Map([...app.channels.values()].map((channel) => [channel.key, channel.id]));
  for (const [name, key] of Object.entries(KEYS)) if (byKey.has(key)) dash.ids[name] = byKey.get(key);
  if (dash.ids.lambda === undefined && byKey.has('Lambda1Index')) dash.ids.lambda = byKey.get('Lambda1Index');
}

/** The tachometer's scale, from the tune: the main fuel table's highest engine speed is taken as where the red begins. */
async function findScale() {
  let red = 7500, boost = 2;
  const main = (app.info ? app.info.tables : []).find((table) => table.main && table.in_use !== false);
  try {
    if (main) {                                           // with no tune to go by, the scale it has will do
      const table = await api(`/api/table?parameter=${main.parameter}`);
      if (table.rows.length > 1 && table.row_unit === 'rpm') red = table.rows[table.rows.length - 1];
      if (table.column_unit === 'bar' && table.columns.length) boost = Math.max(0.5, Math.ceil(table.columns[table.columns.length - 1] * 2) / 2 + 0.5);
    }
  } catch { /* the table could not be had: the scale it has will do */ }
  const kept = Number(store.get('fttune-dash-shift'));
  dash.red = red;
  dash.top = Math.ceil((red + 400) / 1000) * 1000;
  dash.shift = kept >= 1000 && kept <= dash.top ? kept : Math.round(red * 0.95 / 100) * 100;
  KEPT.map.hi = boost;
  if (dash.on) build();
}

function frame(now) {
  if (!dash.on) return;
  requestAnimationFrame(frame);
  const dt = Math.min(0.1, (now - dash.last) / 1000 || 0.016);
  dash.last = now;
  dash.blink = Math.floor(now / 70) % 2 === 0;
  const fresh = liveIsFresh(), values = fresh && app.frame ? app.frame.values : {};
  $('dash-wait').hidden = fresh;
  $('view-dash').classList.toggle('stale', !fresh);
  // each value is eased towards what the unit last said, so that hands and bars move and do not jump
  const shown = {};
  for (const [name, id] of Object.entries(dash.ids)) {
    if (values[id] === undefined) { delete dash.shown[name]; continue; }
    const target = dash.views && dash.views[name] ? dash.views[name].value(values[id]) : values[id];
    const had = dash.shown[name];
    const quick = name === 'rpm' || name === 'tps' ? 22 : name === 'gear' ? 1000 : 9;
    dash.shown[name] = had === undefined ? target : had + (target - had) * (1 - Math.exp(-dt * quick));
    shown[name] = dash.shown[name];
  }
  DESIGNS[dash.design].paint(shown);
}

async function stayAwake() {
  try {
    if (dash.on && navigator.wakeLock && !dash.lock) {
      dash.lock = await navigator.wakeLock.request('screen');
      dash.lock.addEventListener('release', () => { dash.lock = null; });
    }
  } catch { /* the screen may sleep: nothing to do about it here */ }
}

/** Show the controls for a moment; a dash that is left alone shows nothing but its gauges. */
function stir() {
  $('view-dash').classList.remove('idle');
  clearTimeout(dash.idle);
  dash.idle = setTimeout(() => $('view-dash').classList.add('idle'), 2600);
}

export function openDash(design) {
  if (DESIGNS[design]) dash.design = design;
  else if (DESIGNS[store.get('fttune-dash-design')]) dash.design = store.get('fttune-dash-design');
  store.set('fttune-dash-design', dash.design);
  findChannels();
  if (document.fonts && document.fonts.load) document.fonts.load('16px Michroma').then(() => { if (dash.on) build(); }).catch(() => {});
  const starting = !dash.on;
  dash.on = true;
  build();
  findScale();
  stayAwake();
  stir();
  if (starting) { dash.last = performance.now(); requestAnimationFrame(frame); }
}

export function closeDash() {
  if (!dash.on) return;
  dash.on = false;
  clearTimeout(dash.idle);
  if (dash.lock) dash.lock.release().catch(() => {});
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
}

function setShift(rpm) {
  dash.shift = Math.min(dash.top, Math.max(1000, rpm));
  store.set('fttune-dash-shift', String(dash.shift));
  if (DESIGNS[dash.design].marksShift) build(); else showShift();     // most designs only light up at the point: nothing to redraw
}

export function wireDash() {
  const view = $('view-dash');
  for (const kind of ['mousemove', 'mousedown', 'touchstart', 'keydown']) view.addEventListener(kind, stir, { passive: true });
  $('dash-designs').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-design]');
    if (button) window.location.hash = `#dash/${button.dataset.design}`;
  });
  $('dash-shift-down').addEventListener('click', () => setShift(dash.shift - 100));
  $('dash-shift-up').addEventListener('click', () => setShift(dash.shift + 100));
  $('dash-full').addEventListener('click', () => {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else view.requestFullscreen().catch(() => {});
  });
  document.addEventListener('fullscreenchange', () => { $('dash-full').textContent = document.fullscreenElement ? t('Leave full screen') : t('Full screen'); });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') stayAwake(); });
  document.addEventListener('keydown', (event) => {
    if (!dash.on || event.metaKey || event.ctrlKey || event.altKey) return;
    const names = Object.keys(DESIGNS);
    if (event.key === 'f' || event.key === 'F') $('dash-full').click();
    else if (event.key >= '1' && event.key <= String(names.length)) window.location.hash = `#dash/${names[Number(event.key) - 1]}`;
    else if (event.key === 'ArrowUp') setShift(dash.shift + 100);
    else if (event.key === 'ArrowDown') setShift(dash.shift - 100);
    else if (event.key === 'Escape' && !document.fullscreenElement) window.location.hash = '#tables';
    else return;
    stir();
  });
}

/** The channel list or the tune changed under a dash that is on: look again at what is what. */
export function refreshDash() {
  if (!dash.on) return;
  const units = JSON.stringify([app.info && app.info.prefs && app.info.prefs.units, app.info && app.info.display]);
  if (dash.units !== undefined && units !== dash.units) { dash.units = units; build(); }      // other units: the gauges again
  dash.units = units;
  const before = dash.known;
  findChannels();
  if (dash.known !== before) findScale();
}
