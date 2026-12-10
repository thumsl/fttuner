// fttune, part of the page
// What every part of the page uses: the state of the page, small helpers, colours, and asking the app behind it.

import { lang } from './i18n.js';

export const $ = (id) => document.getElementById(id);

export const HISTORY = 240;            // live samples kept per channel: twelve seconds at twenty a second

export const TRAIL = 24;               // past positions the mark on a table drags behind it

export const FRESH_S = 1.5;            // live values older than this are shown as stale

// one hue, light to dark: the lines of a table drawn over one axis, in the order of their rows
export const BLUES = ['#cde2fb', '#b7d3f6', '#9ec5f4', '#86b6ef', '#6da7ec', '#5598e7', '#3987e5', '#2a78d6', '#256abf',
  '#1c5cab', '#184f95', '#104281', '#0d366b'];

export const BLUES_RGB = BLUES.map((hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)));

// the heat of a grid and of the 3D surface: from cool to hot through several hues (ColorBrewer's "Spectral", turned
// round), so that the low and the high places of a table stand apart from each other and from what lies between
export const HEAT = ['#5e4fa2', '#3288bd', '#66c2a5', '#abdda4', '#e6f598', '#ffffbf', '#fee08b', '#fdae61', '#f46d43', '#d53e4f', '#9e0142'];

export const HEAT_RGB = HEAT.map((hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)));

export const SMALLEST = 6.5;           // the smallest size the numbers of a grid are drawn at, in px; below it the grid scrolls

export const READABLE = 8;             // the size a grid beside a chart may claim more width to keep

export const CHART_LEAST = 260;        // the width a chart beside a grid is left with while the numbers can still shrink, in px

export const CHART_BARE = 180;         // and the least it is left with to keep the grid from scrolling sideways

export const ICONS = {
  good: '<svg viewBox="0 0 12 12"><circle cx="6" cy="6" r="5" fill="currentColor"/></svg>',
  sim: '<svg viewBox="0 0 12 12"><path d="M6 1.2 10.8 6 6 10.8 1.2 6z" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>',
  idle: '<svg viewBox="0 0 12 12"><circle cx="6" cy="6" r="4.1" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>',
  warning: '<svg viewBox="0 0 12 12"><path d="M6 .8 11.6 11H.4z" fill="currentColor"/></svg>',
  critical: '<svg viewBox="0 0 12 12"><path d="M2 2l8 8M10 2l-8 8" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
};

export const app = {
  info: null,                   // what the app has open (/api/state)
  signature: '',
  down: false,                  // the program behind this page stopped answering
  slow: false,                  // it had not answered yet a moment after the page was opened
  reach: null,                  // whether the browser lets the page from the web reach this computer (connection.js)
  channels: new Map(),          // channel number -> description, for every channel of this map format
  view: 'tables',
  parameter: null,              // the table on screen
  table: null,
  shape: null,                  // that table the way it is drawn (axes possibly swapped)
  swapped: false,
  views: new Set(['grid']),     // the views of a table that are on: grid, lines, surface (at least one)
  on: {},                       // which of them the table on screen is drawn in
  entry: null,                  // the entry of the list whose page of settings is on screen, if one is
  page: null,                   // that page, as the app gave it
  cards: new Map(),             // the tables that page draws: parameter -> table (null where it could not be read)
  card: null,                   // the card of the page the table on screen is drawn in (the others show copies)
  cardsTurn: false,             // whether a table of the page has rows and columns (then its axes can be swapped)
  openBundles: new Set(),       // entries of the list whose own entries are unfolded
  closedGroups: new Set(),      // headings of the list that are folded away
  gridShown: true,
  track: false,                 // whether the live mark can be drawn on it
  geometry: null,
  trail: [],
  nowRow: null, nowColumn: null,
  frame: null, frames: 0, painted: -1,
  history: new Map(),
  vitals: [],
  tiles: [],
  colours: {},
};

/** What a person chose once (kept by the app, over restarts): see the Preferences. */
export const prefs = () => (app.info && app.info.prefs) || { show_off: false, edit_off: false, agent_at_start: false, agent_level: 'normal', favourites: [], language: 'auto' };

export const PAGE = 19;        // what this page needs of the program behind it (its /api/state says what it gives)

export const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export const store = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch { /* a private window: nothing to remember */ } },
};

// ---- small helpers ---------------------------------------------------------------------------

export const esc = (text) => String(text).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

export const formats = new Map();

export function fmt(value, decimals) {
  if (value == null || Number.isNaN(value)) return '–';
  let format = formats.get(decimals);
  if (!format) {
    format = new Intl.NumberFormat('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    formats.set(decimals, format);
  }
  const rounded = Number(value.toFixed(decimals));
  return format.format(rounded === 0 ? 0 : rounded).replace('-', '−');
}

// degrees are written against the number (12°, 5°/s, 10° BTDC); other units, and °C, after a space
export const withUnit = (text, unit) => (unit ? `${text}${unit.startsWith('°') && !/^°[CF]/.test(unit) ? '' : ' '}${unit}` : text);

/** How many decimals it takes to show every one of these numbers exactly (three at most). */
export function decimalsNeeded(values) {
  let needed = 0;
  for (const value of values) {
    while (needed < 3 && Math.abs(value * 10 ** needed - Math.round(value * 10 ** needed)) > 1e-6) needed += 1;
  }
  return needed;
}

export const ascending = (axis) => axis.every((value, i) => i === 0 || value > axis[i - 1]);

/** Where a value falls along an axis of breakpoints, as an index with a fraction; sticks to the ends. */
export function locate(axis, value) {
  const last = axis.length - 1;
  if (last < 1 || value <= axis[0]) return 0;
  if (value >= axis[last]) return last;
  let upper = 1;
  while (axis[upper] <= value) upper += 1;
  return upper - 1 + (value - axis[upper - 1]) / (axis[upper] - axis[upper - 1]);
}

/** The table's value at a position between cells, from the four cells around it. */
export function valueAt(shape, r, c) {
  const r0 = Math.floor(r), c0 = Math.floor(c);
  const r1 = Math.min(r0 + 1, shape.rows.length - 1), c1 = Math.min(c0 + 1, shape.columns.length - 1);
  const fr = r - r0, fc = c - c0;
  const top = shape.cell(r0, c0) * (1 - fc) + shape.cell(r0, c1) * fc;
  const bottom = shape.cell(r1, c0) * (1 - fc) + shape.cell(r1, c1) * fc;
  return top * (1 - fr) + bottom * fr;
}

export const isDark = () => getComputedStyle(document.documentElement).getPropertyValue('--mode').trim() === 'dark';

/** Heat-map colour for a share of the range (0 lowest and coolest, 1 highest and hottest), the same in both themes. */
export function rampAt(share) {
  const x = Math.min(1, Math.max(0, share)) * (HEAT_RGB.length - 1);
  const i = Math.min(HEAT_RGB.length - 2, Math.floor(x));
  return HEAT_RGB[i].map((channel, k) => Math.round(channel + (HEAT_RGB[i + 1][k] - channel) * (x - i)));
}

export function luminance(rgb) {
  const [r, g, b] = rgb.map((channel) => {
    const c = channel / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** White or near-black, whichever reads better on this fill. */
export function inkOn(rgb) {
  const l = luminance(rgb);
  return 1.05 / (l + 0.05) >= (l + 0.05) / 0.0534 ? '#ffffff' : '#0b0b0b';
}

export function niceTicks(low, high, about) {
  let from = low, to = high;
  if (to === from) {
    const pad = Math.abs(from) * 0.1 || 1;
    from -= pad;
    to += pad;
  }
  const raw = (to - from) / about;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / magnitude;
  const step = (norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10) * magnitude;
  const ticks = [];
  for (let k = Math.floor(from / step + 1e-9); k * step < to + step * 0.999; k += 1) ticks.push(Number((k * step).toFixed(10)));
  return { ticks, decimals: Math.min(4, Math.max(0, -Math.floor(Math.log10(step) + 1e-9))) };
}

/** The headers every request to the app carries: the language the page is shown in, for the texts the app sends. */
export const withLanguage = (headers) => ({ 'X-Language': lang(), ...headers });

export const DEFAULT_PORT = 8765;                 // fttune's, without --port
export const PORT_KEPT = 'fttune-port';           // the port chosen on the page served from the web (connection.js)

/** Where the app answers: the server of this page, or, for the page as served from the web (its index.html names
 *  the address, tuner/deploy), the fttune on this computer; for one started with --port N, the port given under
 *  Advanced on the card shown while it does not answer, or ?port=N in the address (which wins). */
export const BACKEND = (() => {
  const named = document.querySelector('meta[name="fttune-backend"]');
  if (!named) return '';
  const asked = new URLSearchParams(window.location.search).get('port') || store.get(PORT_KEPT);
  const port = Number(asked);
  return asked && Number.isInteger(port) && port > 0 && port < 65536 ? `http://127.0.0.1:${port}` : named.content;
})();

/** The address of one of the app's paths ('/api/…'). */
export const backend = (path) => BACKEND + path;

export async function api(path, options = {}) {
  const reply = await fetch(backend(path), { ...options, headers: withLanguage(options.headers) });
  if (!reply.ok) {
    let message = `${reply.status}`;
    try { message = (await reply.json()).error || message; } catch { /* not JSON */ }
    throw Object.assign(new Error(message), { status: reply.status });
  }
  return reply.json();
}

// ---- what is connected -----------------------------------------------------------------------

export const MAC = /Mac|iPhone|iPad/.test(navigator.platform);

export const COMMAND = MAC ? '⌘' : 'Ctrl';

/** The page's face (style.css), for what is drawn on a canvas. */
export const FONT = '"Inter", system-ui, -apple-system, "Segoe UI", sans-serif';

export function readColours() {
  const css = getComputedStyle(document.documentElement);
  const colour = (name) => css.getPropertyValue(name).trim();
  app.colours = { line: colour('--ink-3'), muted: colour('--ink-3'), mark: colour('--series-1'), now: colour('--series-2'), surface: colour('--surface'),
    grid: colour('--line'), axis: colour('--axis'), wash: colour('--wash'), ink: colour('--ink-1'),
    lines: [1, 2, 3, 4, 5, 6].map((place) => colour(`--line-${place}`)) };         // a log's channels, each its own (style.css)
}

export function sized(canvas) {
  const width = canvas.clientWidth, height = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return { ctx, width, height };
}
