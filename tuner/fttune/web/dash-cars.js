// fttune, part of the page
// Three designs of the dash drawn after instrument clusters people know by heart, from photographs of the real ones.
// They follow the look (what is where, the shapes, the figures, the colours of faces and hands); they carry no
// maker's badge and are not copies of the parts. What a tuner wants to see and those clusters never showed (lambda,
// boost, timing) is put where it disturbs least: in the windows of the odometer, in place of the fuel gauge and the
// clock, on a strip under the dials.
//
// Each is drawn on two sheets (see dash.js): `back` is everything that never moves, `face` the hands, digits and lamps.

import { ALL, ALL_PATH, angle, arc, at, attr, dash, DEG, digits, FACE, GRAIN, grained, hand, marks, n2, numbers, points, put, putDigits, share, turn, written } from './dash-kit.js';
import { t } from './i18n.js';

const WHITE = '#f3f2ea', AMBER = '#ffb14a';
const fixed = (value, decimals) => (value === undefined ? '' : value.toFixed(decimals));
// the squarish figures of instrument faces (Michroma, fonts/Michroma-OFL.txt), drawn a little heavier than the font is
const TYPE = `font-family="Michroma, 'Eurostile', 'Helvetica Neue', Arial, sans-serif"`;
const heavy = (colour, by = 1.1) => `${TYPE} stroke="${colour}" stroke-width="${by}" stroke-linejoin="round"`;
const FIGURE = 0.95;                             // how wide that font's figures are, in ems
// the font's own degree sign sits low and reads as a letter o: the sign is taken from a plain font
const unit = (name) => FACE[name].unit.replace('°', '<tspan font-family="Helvetica, Arial, sans-serif">°</tspan>');

/** A line of small lettering, as printed on a face. */
function print(x, y, text, size, look = {}) {
  const { colour = WHITE, opacity = 0.75, anchor = 'middle', spacing = 1.5, slant = false } = look;
  return `<text x="${n2(x)}" y="${n2(y)}" ${TYPE} font-size="${size}" letter-spacing="${spacing}"${slant ? ' font-style="italic"' : ''} fill="${colour}" opacity="${opacity}" text-anchor="${anchor}">${text}</text>`;
}

/** The light a markings' lamp throws round them: a soft copy under the sharp one. For a design's <defs>. */
const lit = (id, spread, strength) => `<filter id="${id}" x="-3%" y="-3%" width="106%" height="106%"><feGaussianBlur stdDeviation="${spread}"/><feComponentTransfer><feFuncA type="linear" slope="${strength}"/></feComponentTransfer><feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge></filter>`;


// ---- the 1992 to 1995 Civic's cluster ---------------------------------------------------------------------------

const EG = { tach: { x: 336, y: 432, r: 186 }, speed: { x: 782, y: 432, r: 232 }, boost: { x: 1136, y: 436, r: 96 }, temp: { x: 1352, y: 436, r: 96 } };
const EG_KMH = 200, EG_FAST = [184, 397];       // the speedometer: where its scale ends, and from where to where its hand turns
// the one lens over all of it: wider at the bottom, its top edge slightly arched; and the hood of the dash over it
const EG_LENS = 'M100 794 Q66 794 70 760 L126 214 Q132 150 196 146 Q800 116 1404 146 Q1468 150 1474 214 L1530 760 Q1534 794 1500 794 Z';
const EG_COWL = 'M-300 1060 L-300 470 Q-80 420 0 250 Q40 60 330 44 L1270 44 Q1560 60 1600 250 Q1680 420 1900 470 L1900 1060 Z';

/** The hand of the tachometer rests pointing left; each thousand revs turns it a little under 30 degrees. */
const egSweep = () => [184, 184 + Math.min(262, 29.2 * dash.top / 1000)];

/** A slim white hand with its shadow on the face, and the black cap it turns under. */
function egHand(id, cx, cy, length, cap, start) {
  const upper = `${cx - 4},${cy - 5} ${cx + length - 12},${cy - 2.4} ${cx + length},${cy} ${cx - 4},${cy}`;
  const lower = `${cx - 4},${cy + 5} ${cx + length - 12},${cy + 2.4} ${cx + length},${cy} ${cx - 4},${cy}`;
  return `<g id="${id}-shade" transform="translate(5 8) rotate(${start} ${cx} ${cy})" opacity="0.45"><polygon points="${cx - 4},${cy - 5} ${cx + length - 12},${cy - 2.4} ${cx + length},${cy} ${cx + length - 12},${cy + 2.4} ${cx - 4},${cy + 5}" fill="#000"/></g>
    <g id="${id}" transform="rotate(${start} ${cx} ${cy})"><polygon points="${upper}" fill="#fbfaf3"/><polygon points="${lower}" fill="#d9d6c9"/></g>
    <circle cx="${cx + 3}" cy="${cy + 5}" r="${cap}" fill="#000" opacity="0.5"/><circle cx="${cx}" cy="${cy}" r="${cap}" fill="url(#eg-hub)"/>
    <ellipse cx="${n2(cx - cap * 0.3)}" cy="${n2(cy - cap * 0.38)}" rx="${n2(cap * 0.42)}" ry="${n2(cap * 0.24)}" fill="#fff" opacity="0.13" transform="rotate(-32 ${n2(cx - cap * 0.3)} ${n2(cy - cap * 0.38)})"/>`;
}

function egTurn(id, cx, cy, degrees) {
  attr(id, 'transform', `rotate(${n2(degrees)} ${cx} ${cy})`);
  attr(`${id}-shade`, 'transform', `translate(5 8) rotate(${n2(degrees)} ${cx} ${cy})`);
}

/** A counter of number wheels, as an odometer's: white figures on black, the last `tenths` wheels the other way round. */
function drum(id, x, y, count, size, tenths) {
  const w = size * 0.74;
  let out = `<rect x="${x - 4}" y="${y - 4}" width="${n2(count * w + 8)}" height="${size + 8}" rx="3" fill="#000" stroke="#2f3134" stroke-width="1.5"/>`;
  for (let i = 0; i < count; i += 1) {
    const light = i >= count - tenths;
    out += `<rect x="${n2(x + i * w + 1)}" y="${y}" width="${n2(w - 2)}" height="${size}" rx="1.5" fill="${light ? '#e9e7dd' : '#0d0d0e'}"/>
      <text id="${id}-${i}" x="${n2(x + i * w + w / 2)}" y="${n2(y + size * 0.78)}" font-size="${size * 0.8}" font-weight="600" class="d-num" fill="${light ? '#0b0b0c' : '#f2f1ea'}" text-anchor="middle"></text>`;
  }
  // the wheels are round: their figures fall into shade at the top and bottom of the window
  return `${out}<rect x="${x}" y="${y}" width="${n2(count * w)}" height="${size}" fill="url(#eg-wheel)" pointer-events="none"/>`;
}

function putDrum(id, count, figures) {
  const text = figures.slice(-count).padStart(count, ' ');
  for (let i = 0; i < count; i += 1) put(`${id}-${i}`, text[i] === ' ' ? '' : text[i]);
}

// what a design says of itself is in the page's language, asked for when the dash is drawn; EG and AP1 are the cars' codes
const eg = {
  name: 'EG',
  get about() { return t('After the cluster of the 1992 to 1995 Civic. Lambda and timing stand in the windows of the odometer and trip meter, boost where the fuel gauge was.'); },
  build() {
    const T = EG.tach, S = EG.speed, B = EG.boost, W = EG.temp, sweep = egSweep();
    const well = (g) => `<circle cx="${g.x}" cy="${g.y}" r="${g.r + 9}" fill="url(#eg-wall)"/><circle cx="${g.x}" cy="${g.y}" r="${g.r + 9}" fill="none" stroke="#000" stroke-opacity="0.8" stroke-width="2"/>
      <circle cx="${g.x}" cy="${g.y}" r="${g.r}" fill="url(#eg-face)"/><circle cx="${g.x}" cy="${g.y}" r="${g.r}" fill="url(#eg-depth)"/>`;
    // the figures: from the first step on round the dial; the nought is written just under where the hand rests
    const figures = (g, turn, hi, step, size, inset, divide = 1) => `${numbers(g.x, g.y, g.r - inset, angle(step, 0, hi, turn[0], turn[1]), turn[1], step, hi, step,
      { colour: WHITE, size, divide, weight: 400, style: TYPE, heavy: size > 30 ? 1.7 : 1.2, hug: FIGURE })}
      <text x="${n2(g.x - g.r + inset + size * 0.3)}" y="${n2(g.y + size * 0.5)}" ${heavy(WHITE, size > 30 ? 1.7 : 1.2)} font-size="${size}" fill="${WHITE}" text-anchor="middle" dominant-baseline="central">0</text>`;
    const lamp = (x, y, w, glyph) => `<rect x="${x}" y="${y}" width="${w}" height="30" rx="5" fill="#070708" stroke="#000" stroke-width="2"/>${glyph}`;
    // the twin gauges: each hand turns about a point at the outer side of its well, its arc towards the other gauge
    const [bx, by] = [B.x - 28, B.y + 4], [wx, wy] = [W.x + 28, W.y + 4];
    const tip = (px, py, r, a, text, size = 14) => { const [x, y] = at(px, py, r, a); return `<text x="${n2(x)}" y="${n2(y)}" ${heavy(WHITE, 0.6)} font-size="${size}" fill="${WHITE}" text-anchor="middle" dominant-baseline="central">${text}</text>`; };
    const bar = (px, py, r0, r1, a, width, colour = WHITE) => { const [x0, y0] = at(px, py, r0, a), [x1, y1] = at(px, py, r1, a); return `<line x1="${n2(x0)}" y1="${n2(y0)}" x2="${n2(x1)}" y2="${n2(y1)}" stroke="${colour}" stroke-width="${width}"/>`; };
    const zero = angle(0, FACE.map.lo, FACE.map.hi, 52, -52);

    const back = `<defs>${GRAIN}${lit('eg-lit', 2.6, 0.5)}
        <linearGradient id="eg-cowl" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1b1c1e"/><stop offset="0.25" stop-color="#0e0f10"/><stop offset="1" stop-color="#060607"/></linearGradient>
        <linearGradient id="eg-panel" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#17181a"/><stop offset="1" stop-color="#0d0e0f"/></linearGradient>
        <linearGradient id="eg-wall" x1="0.15" y1="0.1" x2="0.85" y2="0.9"><stop offset="0" stop-color="#030304"/><stop offset="0.55" stop-color="#0c0d0e"/><stop offset="1" stop-color="#43464b"/></linearGradient>
        <radialGradient id="eg-face" cx="50%" cy="44%" r="62%"><stop offset="0" stop-color="#141517"/><stop offset="1" stop-color="#09090a"/></radialGradient>
        <radialGradient id="eg-depth" cx="57%" cy="60%" r="57%"><stop offset="0.78" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity="0.8"/></radialGradient>
        <linearGradient id="eg-glass" x1="0.15" y1="0" x2="0.55" y2="1"><stop offset="0" stop-color="#fff" stop-opacity="0.1"/><stop offset="0.4" stop-color="#fff" stop-opacity="0.012"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
        <radialGradient id="eg-knob" cx="36%" cy="30%" r="78%"><stop offset="0" stop-color="#4c4e52"/><stop offset="0.45" stop-color="#151617"/><stop offset="1" stop-color="#040405"/></radialGradient>
        <clipPath id="eg-lens"><path d="${EG_LENS}"/></clipPath>
      </defs>
      <rect ${ALL} fill="#020203"/>
      <path d="${EG_COWL}" fill="url(#eg-cowl)"/>${grained(EG_COWL, 0.1, 0.45)}
      <path d="${EG_LENS}" fill="#000" stroke="#000" stroke-width="18" stroke-linejoin="round"/>
      <path d="${EG_LENS}" fill="url(#eg-panel)"/>${grained(EG_LENS, 0.06, 0.3)}
      ${well(T)}${well(S)}${well(B)}${well(W)}
      <g filter="url(#eg-lit)">
        <path d="${arc(T.x, T.y, T.r - 13, angle(dash.red, 0, dash.top, sweep[0], sweep[1]), sweep[1] + 5)}" fill="none" stroke="#e5392b" stroke-width="11"/>
        ${marks(T.x, T.y, T.r - 8, sweep[0], sweep[1], 0, dash.top, 500, 1000, { colour: WHITE, long: 25, short: 15, wide: 8, thin: 3 })}
        ${figures(T, sweep, dash.top, 1000, 33, 56, 1000)}
        ${print(T.x + 22, T.y - 58, 'x1000r/min', 12, { opacity: 0.92, spacing: 0, slant: true })}
        ${marks(S.x, S.y, S.r - 8, EG_FAST[0], EG_FAST[1], 0, EG_KMH, 5, 10, { colour: WHITE, long: 21, short: 12, wide: 5, thin: 2 })}
        ${marks(S.x, S.y, S.r - 8, EG_FAST[0], EG_FAST[1], 0, EG_KMH, 20, 20, { colour: WHITE, long: 29, wide: 8.5 })}
        ${figures(S, EG_FAST, EG_KMH, 20, 22, 50)}
        <text x="${S.x}" y="${S.y + 156}" ${heavy(WHITE, 0.7)} font-size="18" font-style="italic" fill="${WHITE}" text-anchor="middle">km/h</text>
        <path d="${arc(bx, by, 70, 308, 412)}" fill="none" stroke="${WHITE}" stroke-width="4"/>
        ${bar(bx, by, 70, 87, 308, 6)}${bar(bx, by, 70, 87, 412, 6)}${bar(bx, by, 70, 82, zero + 360, 4)}
        ${tip(bx, by, 99, 302, written(FACE.map.hi, FACE.map.hi % 1 ? 1 : 0), 13)}${tip(bx, by, 99, 418, written(FACE.map.lo, 0), 13)}${tip(bx, by, 96, zero + 360, '0', 12)}
        <path d="${arc(wx, wy, 70, 128, 232)}" fill="none" stroke="${WHITE}" stroke-width="4"/>
        ${bar(wx, wy, 70, 87, 128, 6)}${bar(wx, wy, 70, 87, 232, 7, '#e5392b')}${bar(wx, wy, 70, 81, 180, 2.5)}
        ${tip(wx, wy, 99, 122, 'C', 15)}${tip(wx, wy, 99, 238, 'H', 15)}
        <g transform="translate(${W.x + 32} ${W.y + 54}) scale(0.78)" fill="none" stroke="${WHITE}" stroke-width="2.4" stroke-linecap="round"><path d="M0 -16V4"/><circle cx="0" cy="9" r="5" fill="${WHITE}" stroke="none"/><path d="M4 -12h7M4 -6h7M-14 12q5 -4 9 0M5 12q5 -4 9 0"/></g>
      </g>
      <circle cx="${T.x + 54}" cy="${T.y + 6}" r="5" fill="#040405" stroke="#26282b" stroke-width="1.5"/>
      ${print(T.x - 64, T.y + 58, t('GEAR'), 9, { opacity: 0.6, spacing: 2 })}
      ${print(S.x, S.y - 106, 'LAMBDA', 9, { opacity: 0.6, spacing: 2 })}${print(S.x, S.y + 114, `${t('TIMING')} ${unit('ign')}`, 9, { opacity: 0.6, spacing: 2 })}
      ${print(B.x - 32, B.y - 52, t('BOOST'), 8.5, { opacity: 0.7 })}${print(B.x - 32, B.y + 76, 'bar', 8, { opacity: 0.6, spacing: 1 })}
      ${print(W.x + 34, W.y - 52, t('TEMP'), 8.5, { opacity: 0.7 })}
      ${lamp(508, 172, 44, `<path d="M537 187h-14m0 0l7 -6m-7 6l7 6" fill="none" stroke="#1d3a25" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`)}
      ${lamp(1012, 172, 44, `<path d="M1027 187h14m0 0l-7 -6m7 6l-7 6" fill="none" stroke="#1d3a25" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`)}
      <circle cx="${S.x + 236}" cy="${S.y + 222}" r="15" fill="#000" opacity="0.6"/><circle cx="${S.x + 233}" cy="${S.y + 218}" r="13" fill="url(#eg-knob)"/>
      ${['oil', 'fuel', 'bat', 'iat', 'inj', 'tps'].map((name, i) => `${print(330 + i * 188, 714, `${FACE[name].label} ${unit(name)}`, 9.5, { opacity: 0.6 })}
        <rect x="${330 + i * 188 - 56}" y="722" width="112" height="36" rx="4" fill="#050506" stroke="#000" stroke-width="2"/>`).join('')}
      <g clip-path="url(#eg-lens)" pointer-events="none">
        <path d="${EG_LENS}" fill="url(#eg-glass)"/>
        <polygon points="430,100 640,100 400,820 190,820" fill="#fff" opacity="0.028"/><polygon points="720,100 790,100 550,820 480,820" fill="#fff" opacity="0.022"/>
      </g>`;

    const face = `<defs>
        <radialGradient id="eg-hub" cx="36%" cy="30%" r="78%"><stop offset="0" stop-color="#55575c"/><stop offset="0.45" stop-color="#18191b"/><stop offset="1" stop-color="#050506"/></radialGradient>
        <linearGradient id="eg-wheel" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#000" stop-opacity="0.75"/><stop offset="0.3" stop-color="#000" stop-opacity="0"/><stop offset="0.7" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity="0.75"/></linearGradient>
      </defs>
      ${drum('eg-gear', T.x - 76, T.y + 66, 1, 32, 0)}
      ${drum('eg-lambda', S.x - 33.3, S.y - 98, 3, 30, 2)}${drum('eg-ign', S.x - 33.3, S.y + 64, 3, 30, 1)}
      <text id="d-map" x="${B.x - 32}" y="${B.y + 62}" ${TYPE} font-size="14" fill="${WHITE}" text-anchor="middle">–</text>
      <text id="d-ect" x="${W.x + 34}" y="${W.y - 33}" ${TYPE} font-size="14" fill="${WHITE}" text-anchor="middle">–</text>
      ${['oil', 'fuel', 'bat', 'iat', 'inj', 'tps'].map((name, i) => `<text id="d-${name}" x="${330 + i * 188}" y="748" font-size="24" font-weight="600" class="d-num" fill="${WHITE}" text-anchor="middle">–</text>`).join('')}
      <rect id="eg-shift" x="1196" y="252" width="96" height="32" rx="5" fill="#070708" stroke="#000" stroke-width="2"/>
      <text x="1244" y="273" ${TYPE} font-size="10.5" letter-spacing="2" fill="#000" opacity="0.62" text-anchor="middle">${t('SHIFT')}</text>
      ${egHand('eg-rpm', T.x, T.y, T.r - 22, 25, sweep[0])}${egHand('eg-speed', S.x, S.y, S.r - 24, 29, EG_FAST[0])}
      ${egHand('eg-map', bx, by, 80, 12, 52)}${egHand('eg-ect', wx, wy, 80, 12, 128)}`;
    return { back, face };
  },
  paint(v) {
    const T = EG.tach, S = EG.speed, B = EG.boost, W = EG.temp, sweep = egSweep(), rpm = v.rpm || 0;
    egTurn('eg-rpm', T.x, T.y, angle(rpm, 0, dash.top, sweep[0], sweep[1]));
    egTurn('eg-speed', S.x, S.y, angle(v.speed || 0, 0, EG_KMH, EG_FAST[0], EG_FAST[1]));
    egTurn('eg-map', B.x - 28, B.y + 4, angle(v.map === undefined ? FACE.map.lo : v.map, FACE.map.lo, FACE.map.hi, 52, -52));
    egTurn('eg-ect', W.x + 28, W.y + 4, angle(v.ect === undefined ? 40 : v.ect, 40, 120, 128, 232));
    putDrum('eg-lambda', 3, v.lambda === undefined ? '' : v.lambda.toFixed(2).replace('.', ''));
    putDrum('eg-ign', 3, v.ign === undefined ? '' : Math.abs(v.ign).toFixed(1).replace('.', ''));
    putDrum('eg-gear', 1, v.gear >= 1 ? String(Math.round(v.gear)) : '');
    attr('eg-shift', 'fill', rpm >= dash.shift ? (dash.blink ? '#ff3b30' : '#4a1512') : rpm >= dash.shift * 0.93 ? '#ffb020' : '#070708');
    for (const name of ['map', 'ect', 'oil', 'fuel', 'bat', 'iat', 'inj', 'tps']) put(`d-${name}`, written(v[name], FACE[name].decimals));
  },
};


// ---- the S2000's cluster: an arch of lit bars over a window of large digits ---------------------------------------

// the band of bars follows an ellipse about (cx, cy): from where to where, how wide
const AP = { cx: 800, cy: 660, rx: 700, ry: 539, wide: 86, from: 212, to: 328 };
const AP_LIT = '#ffb24d', AP_DIM = '#6b2f17', AP_RED = '#ff3a26', AP_RED_DIM = '#5c1612', AP_INK = '#ffcfa0', AP_GLOW = '#ff5a1e', AP_PRINT = '#ff9a4a';
const AP_ARCH = 'M38 660 A762 622 0 0 1 1562 660 L1562 726 Q1562 762 1526 762 L74 762 Q38 762 38 726 Z';
const AP_BARS = 16;                              // in each of the two bars at the sides
const AP_DOWN = 34;                              // the whole cluster is drawn this much lower, to sit in the middle of the sheet
const apAt = (t, inset = 0) => [AP.cx + (AP.rx - inset) * Math.cos(t * DEG), AP.cy + (AP.ry - inset) * Math.sin(t * DEG)];
const apT = (rpm) => AP.from + (AP.to - AP.from) * rpm / dash.top;

/** The bars of the tachometer, one for every 50 revs: as they are when dark, or as they are when lit. */
function apBars(on) {
  const count = Math.round(dash.top / 50), each = (AP.to - AP.from) / count;
  let out = '';
  for (let i = 0; i < count; i += 1) {
    const t0 = AP.from + (i + 0.2) * each, t1 = AP.from + (i + 0.8) * each, red = (i + 1) * 50 > dash.red;
    out += `<polygon points="${points([apAt(t0), apAt(t1), apAt(t1, AP.wide), apAt(t0, AP.wide)])}" fill="${red ? (on ? AP_RED : AP_RED_DIM) : (on ? AP_LIT : AP_DIM)}"/>`;
  }
  return out;
}

/** The part of the band from its start to `part` of the way along, a little wider than the bars: what is lit is cut out with it. */
function apReach(part, outer = -14, inner = AP.wide + 14) {
  const end = AP.from + (AP.to - AP.from) * part, list = [];
  for (let t = AP.from - 0.5; t < end; t += 3) list.push(apAt(t, outer));
  list.push(apAt(end, outer), apAt(end, inner));
  for (let t = end - 3; t > AP.from - 0.5; t -= 3) list.push(apAt(t, inner));
  list.push(apAt(AP.from - 0.5, inner));
  return points(list);
}

/** One of the two bars at the sides: its blocks from x on, dark or lit. */
function apBlocks(x, y, on, redLast = 2) {
  let out = '';
  for (let i = 0; i < AP_BARS; i += 1) {
    const red = i >= AP_BARS - redLast;
    out += `<rect x="${x + i * 15}" y="${y}" width="11.5" height="24" rx="1.5" fill="${red ? (on ? AP_RED : AP_RED_DIM) : (on ? AP_LIT : AP_DIM)}"/>`;
  }
  return out;
}

/** A window of a display lit from behind. */
const apWindow = (x, y, w, h) => `<rect x="${x - 3}" y="${y - 3}" width="${w + 6}" height="${h + 6}" rx="11" fill="#000"/><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="8" fill="url(#ap-lcd)"/>
  <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="8" fill="none" stroke="#000" stroke-opacity="0.55" stroke-width="3"/>`;

const AP_PILLS = ['oil', 'fuel', 'bat', 'iat', 'inj', 'tps'];
const apPillX = (i) => 800 + (i - 2.5) * 236;

const ap1 = {
  name: 'AP1',
  get about() { return t('After the digital cluster of the S2000: the revs as an arch of lit bars over the speed in large digits. Lambda and timing stand where the odometer was, boost in the bar of the fuel gauge.'); },
  build() {
    let scale = '';
    for (let rpm = 0; rpm <= dash.top; rpm += 500) {
      const along = apT(rpm);
      if (rpm % 1000) { const [x, y] = apAt(along, AP.wide + 17); scale += `<circle cx="${n2(x)}" cy="${n2(y)}" r="2.8" fill="${WHITE}"/>`; continue; }
      const [x0, y0] = apAt(along, AP.wide + 9), [x1, y1] = apAt(along, AP.wide + 29), [x, y] = apAt(along, AP.wide + 66);
      scale += `<line x1="${n2(x0)}" y1="${n2(y0)}" x2="${n2(x1)}" y2="${n2(y1)}" stroke="${WHITE}" stroke-width="6.5"/>
        <text x="${n2(x)}" y="${n2(y)}" ${heavy(WHITE, 1.5)} font-size="31" fill="${WHITE}" text-anchor="middle" dominant-baseline="central">${rpm / 1000}</text>`;
    }
    const [zx, zy] = apAt(AP.from, AP.wide + 66), nought = 1140 + 240 * share(0, FACE.map.lo, FACE.map.hi);
    const glyph = `fill="none" stroke="${WHITE}" stroke-width="2.4" stroke-linecap="round"`;

    const back = `<defs>${GRAIN}${lit('ap-lit', 2.4, 0.45)}
        <linearGradient id="ap-hood" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#151617"/><stop offset="0.5" stop-color="#0b0b0c"/><stop offset="1" stop-color="#050506"/></linearGradient>
        <radialGradient id="ap-panel" cx="50%" cy="35%" r="75%"><stop offset="0" stop-color="#0b0b0c"/><stop offset="1" stop-color="#030304"/></radialGradient>
        <linearGradient id="ap-lcd" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#5c1d12"/><stop offset="0.5" stop-color="#6a2315"/><stop offset="1" stop-color="#4a150d"/></linearGradient>
        <linearGradient id="ap-silver" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8d9196"/><stop offset="0.16" stop-color="#5d6166"/><stop offset="0.6" stop-color="#3d4044"/><stop offset="1" stop-color="#1c1e20"/></linearGradient>
        <linearGradient id="ap-sheen" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset="0.5" stop-color="#fff" stop-opacity="0.2"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
        <linearGradient id="ap-glass" x1="0.2" y1="0" x2="0.5" y2="1"><stop offset="0" stop-color="#fff" stop-opacity="0.085"/><stop offset="0.45" stop-color="#fff" stop-opacity="0.01"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
        <clipPath id="ap-arch"><path d="${AP_ARCH}"/></clipPath>
      </defs>
      <rect ${ALL} fill="url(#ap-hood)"/>${grained(ALL_PATH, 0.09, 0.45)}
      <g transform="translate(0 ${AP_DOWN})">
      <path d="${AP_ARCH}" fill="#000" stroke="#000" stroke-width="16" stroke-linejoin="round"/>
      <path d="${AP_ARCH}" fill="url(#ap-panel)"/>
      <path d="M38 660 A762 622 0 0 1 1562 660" fill="none" stroke="#fff" stroke-opacity="0.07" stroke-width="2" transform="translate(0 5)"/>
      <polygon points="${apReach(1, -4, AP.wide + 4)}" fill="#3a1a0e" opacity="0.55"/>
      ${apBars(false)}
      <g filter="url(#ap-lit)">${scale}
        <text x="${n2(zx + 30)}" y="${n2(zy + 9)}" ${TYPE} font-size="11" fill="${WHITE}" opacity="0.92">x1000r/min</text>
        <text x="198" y="511" ${heavy(WHITE, 0.8)} font-size="17" fill="${WHITE}" text-anchor="middle" dominant-baseline="central">C</text>
        <text x="482" y="511" ${heavy(WHITE, 0.8)} font-size="17" fill="${WHITE}" text-anchor="middle" dominant-baseline="central">H</text>
        <path d="M220 534H460" stroke="${WHITE}" stroke-width="2.5"/><path d="M448 534V526" stroke="${AP_RED}" stroke-width="3"/>
        <g transform="translate(232 468) scale(0.82)" ${glyph}><path d="M0 -16V4"/><circle cx="0" cy="9" r="5" fill="${WHITE}" stroke="none"/><path d="M4 -12h7M4 -6h7M-14 12q5 -4 9 0M5 12q5 -4 9 0"/></g>
        <text x="1118" y="511" ${heavy(WHITE, 0.6)} font-size="14" fill="${WHITE}" text-anchor="middle" dominant-baseline="central">${written(FACE.map.lo, 0)}</text>
        <text x="1404" y="511" ${heavy(WHITE, 0.6)} font-size="14" fill="${WHITE}" text-anchor="middle" dominant-baseline="central">${written(FACE.map.hi, FACE.map.hi % 1 ? 1 : 0)}</text>
        <path d="M1140 534H1380" stroke="${WHITE}" stroke-width="2.5"/><path d="M${n2(nought)} 534V524" stroke="${WHITE}" stroke-width="3"/>
        <text x="${n2(nought)}" y="552" ${TYPE} font-size="10" fill="${WHITE}" opacity="0.85" text-anchor="middle">0</text>
        ${print(1352, 486, t('BOOST'), 10.5, { opacity: 0.95 })}
      </g>
      ${apBlocks(220, 498, false)}${apBlocks(1140, 498, false)}
      ${apWindow(650, 325, 300, 186)}${apWindow(650, 517, 300, 86)}${apWindow(540, 409, 88, 102)}
      ${print(584, 428, t('GEAR'), 9, { colour: AP_PRINT, opacity: 0.9, spacing: 2 })}
      ${print(664, 537, 'LAMBDA', 9, { colour: AP_PRINT, opacity: 0.9, anchor: 'start', spacing: 1.5 })}${print(936, 537, t('TIMING'), 9, { colour: AP_PRINT, opacity: 0.9, anchor: 'end', spacing: 1.5 })}
      <text x="966" y="502" ${heavy(AP_GLOW, 0.5)} font-size="19" fill="${AP_GLOW}">km/h</text>
      <rect x="58" y="664" width="1484" height="54" rx="6" fill="url(#ap-silver)"/><rect x="58" y="665" width="1484" height="3" fill="url(#ap-sheen)"/>
      ${AP_PILLS.map((name, i) => `<rect x="${apPillX(i) - 110}" y="672" width="220" height="38" rx="19" fill="#060607" stroke="#000" stroke-width="2"/>
        <path d="M${apPillX(i) - 90} 709.5H${apPillX(i) + 90}" stroke="#fff" stroke-opacity="0.16" stroke-width="1"/>
        ${print(apPillX(i) - 94, 695.5, `${FACE[name].label} <tspan opacity="0.7">${unit(name)}</tspan>`, 8.5, { anchor: 'start', opacity: 0.85, spacing: 0.8 })}`).join('')}
      <g clip-path="url(#ap-arch)" pointer-events="none"><path d="${AP_ARCH}" fill="url(#ap-glass)"/>
        <polygon points="330,0 520,0 300,780 110,780" fill="#fff" opacity="0.022"/><polygon points="640,0 700,0 480,780 420,780" fill="#fff" opacity="0.018"/></g>
      </g>`;

    const face = `<g transform="translate(0 ${AP_DOWN})"><defs>
        <clipPath id="ap-lit-part"><polygon id="ap-reach" points="${apReach(0)}"/></clipPath>
        <clipPath id="ap-temp-part"><rect id="ap-temp-reach" x="218" y="494" width="0" height="32"/></clipPath>
        <clipPath id="ap-map-part"><rect id="ap-map-reach" x="1138" y="494" width="0" height="32"/></clipPath>
      </defs>
      <g clip-path="url(#ap-lit-part)"><polygon points="${apReach(1, -9, AP.wide + 9)}" fill="${AP_GLOW}" opacity="0.2"/><polygon points="${apReach(1, -3, AP.wide + 3)}" fill="${AP_GLOW}" opacity="0.22"/>${apBars(true)}</g>
      <g clip-path="url(#ap-temp-part)"><rect x="214" y="493" width="252" height="34" rx="4" fill="${AP_GLOW}" opacity="0.22"/>${apBlocks(220, 498, true)}</g>
      <g clip-path="url(#ap-map-part)"><rect x="1134" y="493" width="252" height="34" rx="4" fill="${AP_GLOW}" opacity="0.22"/>${apBlocks(1140, 498, true)}</g>
      <rect id="ap-flash" x="650" y="325" width="300" height="186" rx="8" fill="#ff2a14" opacity="0"/>
      ${digits('ap-big', 934, 354, 128, 3, AP_INK, 0.07, AP_GLOW)}
      ${digits('ap-gear', 612, 438, 62, 1, AP_INK, 0.07, AP_GLOW)}
      ${digits('ap-lambda', 752, 548, 40, 3, AP_INK, 0.07, AP_GLOW)}${digits('ap-ign', 934, 548, 40, 4, AP_INK, 0.07, AP_GLOW)}
      <text id="ap-shift" x="1052" y="400" ${heavy(AP_RED, 0.8)} font-size="21" letter-spacing="3" fill="${AP_RED}" opacity="0.1" text-anchor="middle">${t('SHIFT')}</text>
      <text x="340" y="562" ${TYPE} font-size="12" fill="${AP_PRINT}" text-anchor="middle"><tspan id="d-ect">–</tspan><tspan dx="5" opacity="0.75" font-size="10">${unit('ect')}</tspan></text>
      <text x="1260" y="574" ${TYPE} font-size="12" fill="${AP_PRINT}" text-anchor="middle"><tspan id="d-map">–</tspan><tspan dx="5" opacity="0.75" font-size="10">bar</tspan></text>
      ${AP_PILLS.map((name, i) => `<text id="d-${name}" x="${apPillX(i) + 93}" y="698.5" class="d-num" font-size="21" fill="${AP_INK}" text-anchor="end">–</text>`).join('')}</g>`;
    return { back, face };
  },
  paint(v) {
    const rpm = v.rpm || 0, count = Math.round(dash.top / 50), over = rpm >= dash.shift;
    attr('ap-reach', 'points', apReach(Math.min(count, Math.round(rpm / 50)) / count));
    putDigits('ap-big', 3, v.speed === undefined ? '' : String(Math.min(999, Math.round(v.speed))), 0.07);
    putDigits('ap-gear', 1, v.gear >= 1 ? String(Math.round(v.gear)) : '', 0.07);
    putDigits('ap-lambda', 3, fixed(v.lambda, 2), 0.07);
    putDigits('ap-ign', 4, fixed(v.ign, 1), 0.07);
    const blocks = (value, lo, hi) => (value === undefined ? '0' : String(4 + 15 * Math.max(1, Math.round(AP_BARS * share(value, lo, hi)))));
    attr('ap-temp-reach', 'width', blocks(v.ect, 40, 120));
    attr('ap-map-reach', 'width', blocks(v.map, FACE.map.lo, FACE.map.hi));
    attr('ap-flash', 'opacity', over && dash.blink ? '0.55' : '0');
    attr('ap-shift', 'opacity', over ? (dash.blink ? '1' : '0.35') : '0.1');
    for (const name of ['ect', 'map', ...AP_PILLS]) put(`d-${name}`, written(v[name], FACE[name].decimals));
  },
};


// ---- five round instruments in a row, their rims overlapping, the tachometer largest and in the middle -------------

const FV_Y = 392, FV_RIM = 13, FV_TURN = [135, 405], FV_SMALL = [150, 390], FV_HAND = '#ff4f1c';
const FV = { rpm: { x: 800, r: 210 }, oil: { x: 428, r: 149 }, map: { x: 1172, r: 149 }, ect: { x: 154, r: 112 }, lambda: { x: 1446, r: 112 } };
const FV_STRIP = ['inj', 'duty', 'bat', 'iat', 'fuel', 'tps'];

/** An instrument's rim and face, with the shadow it throws on the dash. */
const fvPlate = (g) => `<circle cx="${g.x + 4}" cy="${FV_Y + 9}" r="${g.r + FV_RIM + 4}" fill="#000" opacity="0.6"/>
  <circle cx="${g.x}" cy="${FV_Y}" r="${g.r + FV_RIM}" fill="url(#fv-rim)"/>
  <circle cx="${g.x}" cy="${FV_Y}" r="${g.r + FV_RIM - 1.2}" fill="none" stroke="#fff" stroke-opacity="0.16" stroke-width="1.2"/>
  <circle cx="${g.x}" cy="${FV_Y}" r="${n2(g.r + 3.5)}" fill="none" stroke="url(#fv-lip)" stroke-width="7"/>
  <circle cx="${g.x}" cy="${FV_Y}" r="${g.r}" fill="url(#fv-face)"/><circle cx="${g.x}" cy="${FV_Y}" r="${g.r}" fill="url(#fv-depth)"/>`;

/** The light on an instrument's glass. */
const fvGlass = (g) => `<ellipse cx="${n2(g.x - g.r * 0.2)}" cy="${n2(FV_Y - g.r * 0.5)}" rx="${n2(g.r * 0.7)}" ry="${n2(g.r * 0.36)}" fill="url(#fv-glass)" transform="rotate(-18 ${n2(g.x - g.r * 0.2)} ${n2(FV_Y - g.r * 0.5)})"/>`;

/** A window in a face with a number in it, as the windows of an odometer. */
const fvWindow = (x, y, w, h) => `<rect x="${n2(x - w / 2)}" y="${n2(y)}" width="${n2(w)}" height="${n2(h)}" rx="3" fill="#000" stroke="#303236" stroke-width="1.5"/>`;

/** One of the four smaller instruments: what stays, and what moves. Its hand never reaches the lower third of the
    face, where its name stands and a window with the value in figures. */
function fvSmall(name, lo, hi, step, major, numbered, decimals = 0, redFrom = Infinity) {
  const g = FV[name], r = g.r, size = r * 0.135, w = r * 0.72, h = r * 0.22, top = FV_Y + r * 0.45;
  return {
    back: `${marks(g.x, FV_Y, r - 10, FV_SMALL[0], FV_SMALL[1], lo, hi, step, major, { colour: WHITE, long: r * 0.15, short: r * 0.08, wide: r * 0.034, thin: 1.8, redFrom, red: '#ff4a3d' })}
      ${numbers(g.x, FV_Y, r * 0.66, FV_SMALL[0], FV_SMALL[1], lo, hi, numbered, { colour: WHITE, size, weight: 400, decimals, trim: true, redFrom, red: '#ff4a3d', style: TYPE, heavy: size * 0.05, hug: FIGURE })}
      ${print(g.x, FV_Y + r * 0.36, FACE[name].label, r * 0.062, { opacity: 0.85, spacing: 2 })}
      ${fvWindow(g.x, top, w, h)}`,
    face: `<text x="${g.x}" y="${n2(top + h * 0.75)}" text-anchor="middle" fill="${WHITE}"><tspan id="d-${name}" class="d-num" font-size="${n2(h * 0.72)}">–</tspan><tspan dx="${n2(h * 0.14)}" font-size="${n2(h * 0.42)}" opacity="0.65">${FACE[name].unit}</tspan></text>
      ${hand(`fv-${name}`, g.x, FV_Y, r - 26, { colour: FV_HAND, tail: r * 0.08, wide: r * 0.05, cap: r * 0.105, capColour: '#0b0b0c', start: FV_SMALL[0] })}`,
  };
}

const five = {
  get name() { return t('Five dials'); },
  get about() { return t('After the five dials of the air-cooled 911, the tachometer in the middle. Boost stands where the speedometer was, lambda where the clock was.'); },
  build() {
    const T = FV.rpm, y = FV_Y, boostStep = FACE.map.hi - FACE.map.lo > 2.5 ? 1 : 0.5;
    const small = [fvSmall('ect', 40, 120, 10, 20, 20, 0, 110), fvSmall('lambda', 0.6, 1.4, 0.05, 0.2, 0.2, 1),
      fvSmall('oil', 0, FACE.oil.hi, 0.5, 1, 2), fvSmall('map', FACE.map.lo, FACE.map.hi, 0.1, 0.5, boostStep, boostStep === 1 ? 0 : 1)];
    const back = `<defs>${GRAIN}${lit('fv-lit', 2.2, 0.4)}
        <radialGradient id="fv-dash" cx="50%" cy="46%" r="70%"><stop offset="0" stop-color="#161617"/><stop offset="0.6" stop-color="#0c0c0d"/><stop offset="1" stop-color="#050506"/></radialGradient>
        <linearGradient id="fv-rim" x1="0.2" y1="0" x2="0.8" y2="1"><stop offset="0" stop-color="#5a5d63"/><stop offset="0.25" stop-color="#1d1e21"/><stop offset="0.6" stop-color="#08080a"/><stop offset="1" stop-color="#2f3135"/></linearGradient>
        <linearGradient id="fv-lip" x1="0.2" y1="0" x2="0.8" y2="1"><stop offset="0" stop-color="#020203"/><stop offset="0.55" stop-color="#101113"/><stop offset="1" stop-color="#4a4d53"/></linearGradient>
        <radialGradient id="fv-face" cx="50%" cy="44%" r="62%"><stop offset="0" stop-color="#121214"/><stop offset="1" stop-color="#08080a"/></radialGradient>
        <radialGradient id="fv-depth" cx="56%" cy="59%" r="56%"><stop offset="0.8" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity="0.75"/></radialGradient>
        <radialGradient id="fv-glass" cx="50%" cy="50%" r="50%"><stop offset="0" stop-color="#fff" stop-opacity="0.085"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>
      </defs>
      <rect ${ALL} fill="url(#fv-dash)"/>${grained(ALL_PATH, 0.1, 0.5)}
      ${fvPlate(FV.ect)}${fvPlate(FV.lambda)}${fvPlate(FV.oil)}${fvPlate(FV.map)}${fvPlate(T)}
      <g filter="url(#fv-lit)">
        ${small.map((one) => one.back).join('')}
        <path d="${arc(T.x, y, T.r - 8, angle(dash.red, 0, dash.top, FV_TURN[0], FV_TURN[1]), FV_TURN[1])}" fill="none" stroke="#e0301f" stroke-width="12"/>
        ${marks(T.x, y, T.r - 14, FV_TURN[0], FV_TURN[1], 0, dash.top, 100, 500, { colour: WHITE, long: 19, short: 10, wide: 3.5, thin: 1.6 })}
        ${marks(T.x, y, T.r - 14, FV_TURN[0], FV_TURN[1], 0, dash.top, 1000, 1000, { colour: WHITE, long: 30, wide: 6.5 })}
        ${numbers(T.x, y, T.r - 74, FV_TURN[0], FV_TURN[1], 0, dash.top, 1000, { colour: WHITE, size: 40, weight: 400, divide: 1000, redFrom: dash.red, red: '#ff4a3d', style: TYPE, heavy: 1.8, hug: FIGURE })}
        ${print(T.x, y + 60, '1/min x 1000', 11.5, { opacity: 0.9, spacing: 1 })}
      </g>
      ${fvWindow(T.x, y - 100, 46, 52)}
      ${print(T.x, y + 84, `${t('TIMING')} ${unit('ign')}`, 9.5, { opacity: 0.7, spacing: 2.5 })}
      <rect x="${T.x - 62}" y="${y + 92}" width="124" height="44" rx="4" fill="#020202" stroke="#303236" stroke-width="1.5"/>
      ${FV_STRIP.map((name, i) => `${print(300 + i * 200, 738, `${FACE[name].label}  <tspan opacity="0.7">${unit(name)}</tspan>`, 10, { opacity: 0.7, spacing: 2 })}
        <rect x="${300 + i * 200 - 66}" y="748" width="132" height="46" rx="5" fill="#030303" stroke="#26282b" stroke-width="1.5"/>`).join('')}
      ${fvGlass(FV.ect)}${fvGlass(FV.lambda)}${fvGlass(FV.oil)}${fvGlass(FV.map)}${fvGlass(T)}`;
    const face = `${small.map((one) => one.face).join('')}
      <text id="fv-gear" x="${T.x}" y="${y - 60}" class="d-num" font-size="38" fill="${WHITE}" text-anchor="middle"></text>
      ${digits('fv-ign', T.x + 54, y + 100, 28, 4, AMBER)}
      <circle id="fv-shift" cx="${T.x}" cy="${y + 166}" r="12" fill="#141516" stroke="#34363a" stroke-width="2"/>
      ${hand('fv-rpm', T.x, y, T.r - 40, { colour: FV_HAND, tail: 18, wide: 9, cap: 23, capColour: '#0b0b0c', start: FV_TURN[0] })}
      ${FV_STRIP.map((name, i) => `<text id="d-${name}" x="${300 + i * 200}" y="783" class="d-num" font-size="31" fill="${WHITE}" text-anchor="middle">–</text>`).join('')}`;
    return { back, face };
  },
  paint(v) {
    const rpm = v.rpm || 0, y = FV_Y, [from, to] = FV_SMALL;
    turn('fv-rpm', FV.rpm.x, y, angle(rpm, 0, dash.top, FV_TURN[0], FV_TURN[1]));
    turn('fv-ect', FV.ect.x, y, angle(v.ect === undefined ? 40 : v.ect, 40, 120, from, to));
    turn('fv-lambda', FV.lambda.x, y, angle(v.lambda === undefined ? 0.6 : v.lambda, 0.6, 1.4, from, to));
    turn('fv-oil', FV.oil.x, y, angle(v.oil || 0, 0, FACE.oil.hi, from, to));
    turn('fv-map', FV.map.x, y, angle(v.map === undefined ? FACE.map.lo : v.map, FACE.map.lo, FACE.map.hi, from, to));
    putDigits('fv-ign', 4, fixed(v.ign, 1));
    put('fv-gear', v.gear >= 1 ? String(Math.round(v.gear)) : '');
    attr('fv-shift', 'fill', rpm >= dash.shift ? (dash.blink ? '#ff3b30' : '#3a1210') : rpm >= dash.shift * 0.93 ? '#ffb020' : '#141516');
    for (const name of ['ect', 'lambda', 'oil', 'map', ...FV_STRIP]) put(`d-${name}`, written(v[name], FACE[name].decimals));
  },
};

export const CARS = { eg, ap1, five };
