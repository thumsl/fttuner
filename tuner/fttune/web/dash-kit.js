// fttune, part of the page
// What the designs of the dash are drawn with: the values and their ranges, colours, and the parts of an instrument
// (arcs, marks, numbers, hands, lit-segment digits). Every design is drawn on one 1600 x 900 sheet.

import { t } from './i18n.js';

export const DEG = Math.PI / 180;

// what is shown, by the unit's own name for the channel
export const KEYS = {
  rpm: 'RPMIndex', map: 'MAPIndex', tps: 'TPSIndex', lambda: 'LambdaMF_Index', inj: 'InjBankAIndex', duty: 'InjBankADutyIndex',
  ign: 'IgnAdvanceIndex', ect: 'EngineTempIndex', iat: 'AirTempIndex', bat: 'VBatIndex', oil: 'OilPressureIndex',
  fuel: 'FuelPressureIndex', gear: 'ActualGearIndex', speed: 'WheelSpeed_RearIndex',
};
// how each is written on a gauge: its name, its range, its unit, how many decimals. The ranges are the dash's own, chosen
// to suit most engines; the top of the boost gauge is taken from the tune's main table where there is one. A name is in
// the page's language, asked for each time a design is drawn (lambda is lambda in every language).
export const FACE = {
  map: { get label() { return t('BOOST'); }, unit: 'bar', lo: -1, hi: 2, decimals: 2 },
  lambda: { label: 'LAMBDA', unit: 'λ', lo: 0.6, hi: 1.4, decimals: 2, middle: 1 },
  oil: { get label() { return t('OIL'); }, unit: 'bar', lo: 0, hi: 8, decimals: 1 },
  ect: { get label() { return t('WATER'); }, unit: '°C', lo: 0, hi: 130, decimals: 0 },
  fuel: { get label() { return t('FUEL'); }, unit: 'bar', lo: 0, hi: 8, decimals: 1 },
  bat: { get label() { return t('BATTERY'); }, unit: 'V', lo: 8, hi: 16, decimals: 1 },
  tps: { get label() { return t('THROTTLE'); }, unit: '%', lo: 0, hi: 100, decimals: 0 },
  iat: { get label() { return t('AIR'); }, unit: '°C', lo: -10, hi: 80, decimals: 0 },
  ign: { get label() { return t('TIMING'); }, unit: '°', lo: -10, hi: 50, decimals: 1 },
  inj: { get label() { return t('INJECTION'); }, unit: 'ms', lo: 0, hi: 20, decimals: 2 },
  duty: { get label() { return t('DUTY'); }, unit: '%', lo: 0, hi: 100, decimals: 0 },
  speed: { get label() { return t('SPEED'); }, unit: 'km/h', lo: 0, hi: 300, decimals: 0 },
};
export const INK = { bright: '#f4f7fa', soft: '#c3ccd5', dim: '#6c7682', faint: '#1a1f25', track: '#12161b', blue: '#2f9bff', ice: '#7fd3ff',
  green: '#35d07f', amber: '#ffb020', red: '#ff3b30' };

export const dash = {
  on: false, design: 'sweep', ids: {}, known: '', target: {}, shown: {}, last: 0, parts: null,
  top: 9000, red: 7500, shift: 7000,          // the tachometer: where its scale ends, where the red starts, where to shift
  idle: null, lock: null, texts: new Map(),
};

// ---- drawing helpers -------------------------------------------------------------------------------

export const at = (cx, cy, r, degrees) => [cx + r * Math.cos(degrees * DEG), cy + r * Math.sin(degrees * DEG)];
export const n2 = (value) => value.toFixed(2);

export function arc(cx, cy, r, from, to) {
  const [x0, y0] = at(cx, cy, r, from), [x1, y1] = at(cx, cy, r, to);
  return `M${n2(x0)} ${n2(y0)}A${r} ${r} 0 ${to - from > 180 ? 1 : 0} 1 ${n2(x1)} ${n2(y1)}`;
}

export const share = (value, lo, hi) => Math.min(1, Math.max(0, (value - lo) / (hi - lo)));
export const written = (value, decimals) => (value === undefined ? '–' : value.toFixed(decimals).replace('-', '−'));

/** Write a text only when it changes: most of what is on a dash stays the same from one frame to the next. */
export function put(id, text) {
  if (dash.texts.get(id) === text) return;
  dash.texts.set(id, text);
  const node = dash.parts[id];
  if (node) node.textContent = text;
}

export function attr(id, name, value) {
  const node = dash.parts[id], key = `${id}@${name}`;
  if (!node || dash.texts.get(key) === value) return;
  dash.texts.set(key, value);
  node.setAttribute(name, value);
}

/** A round gauge: a track, what fills it, the value in its middle. */
export function dial(name, cx, cy, r, colour) {
  const face = FACE[name], from = 150, to = 390, length = r * (to - from) * DEG;
  return `<g>
    <path d="${arc(cx, cy, r, from, to)}" fill="none" stroke="${INK.track}" stroke-width="16" stroke-linecap="round"/>
    <path id="d-${name}-arc" d="${arc(cx, cy, r, from, to)}" fill="none" stroke="${colour}" stroke-width="16" stroke-linecap="round"
      stroke-dasharray="0 ${n2(length + 40)}" data-length="${n2(length)}"/>
    ${face.middle === undefined ? '' : (() => {
    const [x0, y0] = at(cx, cy, r - 15, from + (to - from) * share(face.middle, face.lo, face.hi)), [x1, y1] = at(cx, cy, r + 15, from + (to - from) * share(face.middle, face.lo, face.hi));
    return `<line x1="${n2(x0)}" y1="${n2(y0)}" x2="${n2(x1)}" y2="${n2(y1)}" stroke="${INK.soft}" stroke-width="3" stroke-linecap="round"/>`;
  })()}
    <text id="d-${name}" x="${cx}" y="${cy + 6}" class="d-num" font-size="${r * 0.56}" text-anchor="middle" dominant-baseline="central">–</text>
    <text x="${cx}" y="${cy + r * 0.52}" class="d-unit" font-size="${r * 0.19}" text-anchor="middle">${face.unit}</text>
    <text x="${cx}" y="${cy + r + 18}" class="d-label" font-size="${r * 0.18}" text-anchor="middle">${face.label}</text>
  </g>`;
}

export function paintDial(name, value) {
  const face = FACE[name], node = dash.parts[`d-${name}-arc`];
  put(`d-${name}`, written(value, face.decimals));
  if (!node || value === undefined) return;
  const length = Number(node.dataset.length);
  if (face.middle === undefined) {
    attr(`d-${name}-arc`, 'stroke-dasharray', `${n2(length * share(value, face.lo, face.hi))} ${n2(length + 40)}`);
    return;
  }
  // from the middle outwards: richer than the middle one way, leaner the other
  const here = length * share(value, face.lo, face.hi), middle = length * share(face.middle, face.lo, face.hi);
  attr(`d-${name}-arc`, 'stroke-dasharray', `${n2(Math.max(1, Math.abs(here - middle)))} ${n2(length + 40)}`);
  attr(`d-${name}-arc`, 'stroke-dashoffset', n2(-Math.min(here, middle)));
  attr(`d-${name}-arc`, 'stroke', value < face.middle ? INK.amber : INK.ice);
}

/** A value with its name over it and its unit after it. */
export function figure(name, x, y, size, anchor = 'middle') {
  const face = FACE[name];
  return `<text x="${x}" y="${y - size * 0.95}" class="d-label" font-size="${Math.max(15, size * 0.3)}" text-anchor="${anchor}">${face.label}</text>
    <text x="${x}" y="${y}" text-anchor="${anchor}"><tspan id="d-${name}" class="d-num" font-size="${size}">–</tspan><tspan class="d-unit" font-size="${size * 0.36}" dx="${size * 0.1}">${face.unit}</tspan></text>`;
}

export const zone = (rpm) => (rpm >= dash.shift ? INK.red : rpm >= dash.shift * 0.93 ? INK.amber : rpm >= dash.shift * 0.72 ? INK.green : INK.blue);

// ---- parts of an instrument with a hand ------------------------------------------------------------

/** Where on a dial a value stands, in degrees (0 points right, turning clockwise). */
export const angle = (value, lo, hi, from, to) => from + (to - from) * share(value, lo, hi);

/** The marks around a dial: one every `step`, a longer one every `major`; red from `redFrom` on, if given. */
export function marks(cx, cy, r, from, to, lo, hi, step, major, look = {}) {
  const { colour = '#f2f2ee', red = INK.red, redFrom = Infinity, long = 24, short = 13, wide = 4, thin = 2 } = look;
  let out = '';
  for (let i = 0; lo + i * step <= hi + 1e-9; i += 1) {
    const value = lo + i * step, big = Math.abs(value / major - Math.round(value / major)) < 1e-9, a = angle(value, lo, hi, from, to);
    const [x0, y0] = at(cx, cy, r, a), [x1, y1] = at(cx, cy, r - (big ? long : short), a);
    out += `<line x1="${n2(x0)}" y1="${n2(y0)}" x2="${n2(x1)}" y2="${n2(y1)}" stroke="${value >= redFrom ? red : colour}" stroke-width="${big ? wide : thin}"/>`;
  }
  return out;
}

/** How wide a number is when written, in ems, for a font whose figures are `figure` ems wide. */
const widthOf = (text, figure) => [...text].reduce((sum, ch) => sum + (ch === '.' ? figure * 0.23 : ch === '\u2212' ? figure * 0.72 : figure), 0);

/** The numbers around a dial, one every `step`, written as value / `divide`.
    `heavy` draws them that much bolder than the font is. `hug` (how wide the font's figures are, in ems) keeps every
    number the same distance from the marks, however wide it is and whichever side of the dial it stands on;
    `trim` writes 1 and not 1.0. */
export function numbers(cx, cy, r, from, to, lo, hi, step, look = {}) {
  const { colour = '#f2f2ee', red = INK.red, redFrom = Infinity, size = 40, divide = 1, weight = 700, style = '', decimals = 0, heavy = 0, hug = 0, trim = false } = look;
  let out = '';
  for (let i = 0; lo + i * step <= hi + 1e-9; i += 1) {
    const value = lo + i * step, a = angle(value, lo, hi, from, to), ink = value >= redFrom ? red : colour;
    const written = (trim ? String(Number((value / divide).toFixed(decimals))) : (value / divide).toFixed(decimals)).replace('-', '\u2212');
    const halfWide = widthOf(written, hug) * size / 2, halfHigh = size * 0.385;
    const [x, y] = at(cx, cy, hug ? r + halfHigh - halfWide * Math.abs(Math.cos(a * DEG)) - halfHigh * Math.abs(Math.sin(a * DEG)) : r, a);
    out += `<text x="${n2(x)}" y="${n2(y)}" font-size="${size}" font-weight="${weight}" ${style}${heavy ? ` stroke="${ink}" stroke-width="${heavy}" stroke-linejoin="round"` : ''} fill="${ink}" text-anchor="middle" dominant-baseline="central">${written}</text>`;
  }
  return out;
}

/** A hand that turns about (cx, cy): drawn pointing right, and turned with turn(). Its cap is drawn over it. */
export function hand(id, cx, cy, length, look = {}) {
  const { colour = '#ff5a1f', tail = 34, wide = 9, cap = 22, capColour = '#101012', start = 0 } = look;
  return `<g id="${id}" transform="rotate(${start} ${cx} ${cy})"><polygon points="${cx - tail},${cy - wide / 2} ${cx + length},${cy - 1.2} ${cx + length},${cy + 1.2} ${cx - tail},${cy + wide / 2}" fill="${colour}"/></g>
    <circle cx="${cx}" cy="${cy}" r="${cap}" fill="${capColour}" stroke="#2c2d31" stroke-width="2"/><circle cx="${cx}" cy="${cy}" r="${cap * 0.36}" fill="#1c1d20"/>`;
}

export const turn = (id, cx, cy, degrees) => attr(id, 'transform', `rotate(${n2(degrees)} ${cx} ${cy})`);

// ---- what the designs drawn after real instruments share ---------------------------------------------

/** For a design's <defs>: the grain of a moulded surface, from a photograph of one (textures/NOTICE.txt), as the
    light its bumps catch and as the shade in its pits. */
export const GRAIN = `<pattern id="k-grain" width="300" height="300" patternUnits="userSpaceOnUse"><image href="textures/grain.jpg" width="300" height="300" preserveAspectRatio="none"/></pattern>
  <filter id="k-grain-light" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB"><feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  13 0 0 0 -6.5"/></filter>
  <filter id="k-grain-shade" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB"><feColorMatrix type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  -13 0 0 0 6.24"/></filter>`;

/** That grain on a surface whose outline is the path `shape`: how much light, how much shade. */
export const grained = (shape, light = 0.1, shade = 0.4) => `<path d="${shape}" fill="url(#k-grain)" filter="url(#k-grain-light)" opacity="${light}"/><path d="${shape}" fill="url(#k-grain)" filter="url(#k-grain-shade)" opacity="${shade}"/>`;

export const points = (list) => list.map(([x, y]) => `${n2(x)},${n2(y)}`).join(' ');

// The sheet is 1600 x 900; a screen of another shape shows some of what is round it. A design's background covers this
// much, as a rectangle's attributes and as a path, so that no screen shows an edge where the drawing stops.
export const ALL = 'x="-300" y="-160" width="2200" height="1220"';
export const ALL_PATH = 'M-300 -160H1900V1060H-300Z';

// ---- digits made of lit segments, as on a liquid crystal display ---------------------------------------

const SEGMENTS = { 0: 'abcdef', 1: 'bc', 2: 'abdeg', 3: 'abcdg', 4: 'bcfg', 5: 'acdfg', 6: 'acdefg', 7: 'abc', 8: 'abcdefg', 9: 'abcdfg', '-': 'g', '\u2212': 'g' };

/** `count` digits of seven segments each, the last one ending at x; height h. Written with putDigits(). */
export function digits(id, x, y, h, count, colour, ghost = 0.08, halo = '') {
  const w = h * 0.54, t = h * 0.13, gap = h * 0.2;
  const across = (x0, yc) => `${x0 + t * 0.6},${yc} ${x0 + t * 1.1},${yc - t / 2} ${x0 + w - t * 1.1},${yc - t / 2} ${x0 + w - t * 0.6},${yc} ${x0 + w - t * 1.1},${yc + t / 2} ${x0 + t * 1.1},${yc + t / 2}`;
  const down = (xc, y0, len) => `${xc},${y0 + t * 0.6} ${xc + t / 2},${y0 + t * 1.1} ${xc + t / 2},${y0 + len - t * 1.1} ${xc},${y0 + len - t * 0.6} ${xc - t / 2},${y0 + len - t * 1.1} ${xc - t / 2},${y0 + t * 1.1}`;
  let out = `<g fill="${colour}"${halo ? ` stroke="${halo}" stroke-opacity="0.3" stroke-width="${n2(t * 0.55)}" stroke-linejoin="round" paint-order="stroke"` : ''} transform="translate(${n2(y * 0.105)} 0) skewX(-6)">`;
  for (let i = 0; i < count; i += 1) {
    const x0 = x - (count - i) * (w + gap) + gap, half = (h - t) / 2;
    const shapes = { a: across(x0, y + t / 2), g: across(x0, y + h / 2), d: across(x0, y + h - t / 2),
      f: down(x0 + t / 2, y + t / 2, half), b: down(x0 + w - t / 2, y + t / 2, half),
      e: down(x0 + t / 2, y + h / 2, half), c: down(x0 + w - t / 2, y + h / 2, half) };
    for (const [name, points] of Object.entries(shapes)) out += `<polygon id="${id}-${i}-${name}" points="${points}" opacity="${ghost}"/>`;
    out += `<rect id="${id}-${i}-p" x="${n2(x0 + w + gap * 0.2)}" y="${n2(y + h - t)}" width="${n2(t)}" height="${n2(t)}" opacity="0"/>`;
  }
  return `${out}</g>`;
}

/** Write a number on digits(): right-aligned, with its decimal point; what is not lit is left as a faint ghost. */
export function putDigits(id, count, text, ghost = 0.08) {
  const shown = [];                                       // [character, whether a point follows it], from the left
  for (const ch of text) {
    if (ch === '.' && shown.length) shown[shown.length - 1][1] = true; else shown.push([ch, false]);
  }
  const blank = count - shown.length;
  for (let i = 0; i < count; i += 1) {
    const [ch, point] = i >= blank && shown[i - blank] ? shown[i - blank] : [' ', false];
    const lit = SEGMENTS[ch] || '';
    for (const name of 'abcdefg') attr(`${id}-${i}-${name}`, 'opacity', lit.includes(name) ? '1' : String(ghost));
    attr(`${id}-${i}-p`, 'opacity', point ? '1' : '0');
  }
}
