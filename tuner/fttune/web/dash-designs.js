// fttune, part of the page
// Three designs of the dash that belong to no car: a sweeping tachometer, a race display, and next to nothing.

import { ALL, arc, at, attr, dash, DEG, dial, FACE, figure, INK, n2, paintDial, put, share, written, zone } from './dash-kit.js';
import { t } from './i18n.js';

// a design's name is in the page's language, asked for when the dash is drawn
export const MODERN = {
  // a big tachometer that sweeps three quarters of a circle, four round gauges beside it, a row of figures under it
  sweep: {
    get name() { return t('Sweep'); },
    build() {
      const cx = 800, cy = 442, r = 332, from = 135, to = 405, length = r * (to - from) * DEG;
      const angle = (rpm) => from + (to - from) * rpm / dash.top;
      let marks = '';
      for (let rpm = 0; rpm <= dash.top; rpm += 500) {
        const major = rpm % 1000 === 0, [x0, y0] = at(cx, cy, r - 30, angle(rpm)), [x1, y1] = at(cx, cy, r - (major ? 58 : 44), angle(rpm));
        marks += `<line x1="${n2(x0)}" y1="${n2(y0)}" x2="${n2(x1)}" y2="${n2(y1)}" stroke="${major ? INK.soft : INK.dim}" stroke-width="${major ? 4 : 2}" stroke-linecap="round"/>`;
        if (major) {
          const [tx, ty] = at(cx, cy, r - 94, angle(rpm));
          marks += `<text x="${n2(tx)}" y="${n2(ty)}" class="d-num" font-size="40" fill="${rpm >= dash.red ? INK.red : INK.soft}" text-anchor="middle" dominant-baseline="central">${rpm / 1000}</text>`;
        }
      }
      return `<defs>
          <radialGradient id="sw-back" cx="50%" cy="48%" r="60%"><stop offset="0" stop-color="#0f1a26"/><stop offset="0.55" stop-color="#080b0f"/><stop offset="1" stop-color="#040506"/></radialGradient>
          <linearGradient id="sw-fill" gradientUnits="userSpaceOnUse" x1="${cx - r}" y1="${cy + r}" x2="${cx + r}" y2="${cy - r}">
            <stop offset="0" stop-color="#1b78e6"/><stop offset="0.55" stop-color="#43b4ff"/><stop offset="1" stop-color="#d9f1ff"/></linearGradient>
        </defs>
        <rect ${ALL} fill="url(#sw-back)"/>
        <path d="${arc(cx, cy, r, from, to)}" fill="none" stroke="#161b21" stroke-width="34"/>
        <path d="${arc(cx, cy, r, angle(dash.red), to)}" fill="none" stroke="${INK.red}" stroke-width="34" opacity="0.5"/>
        <path id="d-rpm-glow" d="${arc(cx, cy, r, from, to)}" fill="none" stroke="${INK.blue}" stroke-width="58" opacity="0.14" stroke-dasharray="0 ${n2(length + 60)}" data-length="${n2(length)}"/>
        <path id="d-rpm-arc" d="${arc(cx, cy, r, from, to)}" fill="none" stroke="url(#sw-fill)" stroke-width="34" stroke-dasharray="0 ${n2(length + 60)}"/>
        ${marks}
        <g id="d-rpm-hand" transform="rotate(${from} ${cx} ${cy})"><line x1="${cx + r - 30}" y1="${cy}" x2="${cx + r + 26}" y2="${cy}" stroke="${INK.bright}" stroke-width="7" stroke-linecap="round"/></g>
        <text id="d-gear" x="${cx}" y="${cy - 78}" class="d-num" font-size="92" fill="${INK.ice}" text-anchor="middle"></text>
        <text id="d-rpm" x="${cx}" y="${cy + 26}" class="d-num d-big" font-size="128" text-anchor="middle" dominant-baseline="central">0</text>
        <text x="${cx}" y="${cy + 112}" class="d-label" font-size="20" text-anchor="middle">RPM</text>
        <text id="d-speed" x="${cx}" y="${cy + 196}" class="d-num" font-size="50" fill="${INK.soft}" text-anchor="middle"></text>
        <text id="d-speed-unit" x="${cx}" y="${cy + 224}" class="d-label" font-size="15" text-anchor="middle"></text>
        <rect x="${cx - 150}" y="${cy + 272}" width="300" height="8" rx="4" fill="#161b21"/>
        <rect id="d-tps-bar" x="${cx - 150}" y="${cy + 272}" width="0" height="8" rx="4" fill="${INK.ice}"/>
        <text x="${cx}" y="${cy + 308}" class="d-label" font-size="15" text-anchor="middle">${t('THROTTLE')}</text>
        ${dial('map', 226, 258, 118, INK.blue)}${dial('lambda', 226, 576, 118, INK.ice)}
        ${dial('oil', 1374, 258, 118, INK.amber)}${dial('ect', 1374, 576, 118, INK.green)}
        ${['inj', 'duty', 'ign', 'iat', 'bat', 'fuel'].map((name, i) => figure(name, 300 + i * 200, 862, 46)).join('')}`;
    },
    paint(v) {
      const from = 135, sweep = 270, length = Number(dash.parts['d-rpm-glow'].dataset.length);
      const part = share(v.rpm || 0, 0, dash.top);
      attr('d-rpm-arc', 'stroke-dasharray', `${n2(length * part)} ${n2(length + 60)}`);
      attr('d-rpm-glow', 'stroke-dasharray', `${n2(length * part)} ${n2(length + 60)}`);
      attr('d-rpm-glow', 'stroke', zone(v.rpm || 0));
      attr('d-rpm-hand', 'transform', `rotate(${n2(from + sweep * part)} 800 442)`);
      put('d-rpm', written(v.rpm === undefined ? undefined : Math.round(v.rpm / 10) * 10, 0));
      attr('d-rpm', 'fill', (v.rpm || 0) >= dash.shift && dash.blink ? INK.red : INK.bright);
      put('d-speed', v.speed === undefined ? '' : written(v.speed, 0));
      put('d-speed-unit', v.speed === undefined ? '' : 'KM/H');
      put('d-gear', v.gear >= 1 ? String(Math.round(v.gear)) : '');
      attr('d-tps-bar', 'width', n2(300 * share(v.tps || 0, 0, 100)));
      for (const name of ['map', 'lambda', 'oil', 'ect']) paintDial(name, v[name]);
      for (const name of ['inj', 'duty', 'ign', 'iat', 'bat', 'fuel']) put(`d-${name}`, written(v[name], FACE[name].decimals));
    },
  },

  // a race display: shift lights along the top, the revs as a bar, the gear or the revs large in the middle
  race: {
    get name() { return t('Race'); },
    build() {
      let lights = '', bar = '', scale = '';
      for (let i = 0; i < 15; i += 1) {
        const x = 800 + (i - 7) * 86;
        lights += `<circle id="d-light-${i}-glow" cx="${x}" cy="84" r="46" fill="none"/><circle id="d-light-${i}" cx="${x}" cy="84" r="30" fill="${INK.track}" stroke="${INK.faint}" stroke-width="2"/>`;
      }
      const count = 72, left = 110, width = 1380, each = width / count;
      for (let i = 0; i < count; i += 1) {
        bar += `<rect id="d-seg-${i}" x="${n2(left + i * each)}" y="${n2(176 + 34 * (1 - (i / count) ** 0.6))}" width="${n2(each - 4)}" height="${n2(60 + 34 * (i / count) ** 0.6)}" rx="3" fill="${INK.track}"/>`;
      }
      for (let rpm = 0; rpm <= dash.top; rpm += 1000) {
        scale += `<text x="${n2(left + width * rpm / dash.top)}" y="312" class="d-num" font-size="26" fill="${rpm >= dash.red ? INK.red : INK.dim}" text-anchor="middle">${rpm / 1000}</text>`;
      }
      const tile = (name, x, y, anchor) => `<line x1="${x - (anchor === 'end' ? 400 : 0)}" y1="${y + 34}" x2="${x + (anchor === 'end' ? 0 : 400)}" y2="${y + 34}" stroke="${INK.faint}" stroke-width="2"/>${figure(name, x, y, 104, anchor)}`;
      return `<rect ${ALL} fill="#050607"/>
        ${lights}<g transform="skewX(-10) translate(46 0)">${bar}</g>${scale}
        <text id="d-gear" x="800" y="770" class="d-num d-big" font-size="390" text-anchor="middle"></text>
        <text id="d-rpm" x="800" y="436" class="d-num" font-size="84" fill="${INK.soft}" text-anchor="middle">0</text>
        <text id="d-rpm-wide" x="800" y="650" class="d-num d-big" font-size="300" text-anchor="middle"></text>
        <text id="d-rpm-label" x="800" y="716" class="d-label" font-size="24" text-anchor="middle">RPM</text>
        ${tile('lambda', 70, 470, 'start')}${tile('map', 70, 646, 'start')}${tile('tps', 70, 822, 'start')}
        ${tile('oil', 1530, 470, 'end')}${tile('ect', 1530, 646, 'end')}${tile('fuel', 1530, 822, 'end')}
        ${['bat', 'ign', 'inj'].map((name, i) => figure(name, 620 + i * 180, 868, 36)).join('')}`;
    },
    paint(v) {
      const rpm = v.rpm || 0, shifting = rpm >= dash.shift;
      // the lights come on from 60 % of the shift point, five green, five amber, five red; at the shift point all of them flash
      const lit = Math.floor(15 * share(rpm, dash.shift * 0.6, dash.shift));
      for (let i = 0; i < 15; i += 1) {
        const colour = shifting ? (dash.blink ? INK.ice : INK.track) : i < lit ? (i < 5 ? INK.green : i < 10 ? INK.amber : INK.red) : INK.track;
        attr(`d-light-${i}`, 'fill', colour);
        attr(`d-light-${i}-glow`, 'fill', colour === INK.track ? 'none' : colour);
        attr(`d-light-${i}-glow`, 'opacity', '0.16');
      }
      const count = 72, upTo = Math.round(count * share(rpm, 0, dash.top));
      for (let i = 0; i < count; i += 1) attr(`d-seg-${i}`, 'fill', i < upTo ? zone(dash.top * (i + 0.5) / count) : INK.track);
      const geared = v.gear >= 1;
      put('d-gear', geared ? String(Math.round(v.gear)) : '');
      put('d-rpm', geared ? written(Math.round(rpm / 10) * 10, 0) : '');
      put('d-rpm-wide', geared ? '' : written(v.rpm === undefined ? undefined : Math.round(rpm / 10) * 10, 0));
      put('d-rpm-label', geared ? '' : 'RPM');
      attr('d-rpm-wide', 'fill', shifting && dash.blink ? INK.red : INK.bright);
      for (const name of ['lambda', 'map', 'tps', 'oil', 'ect', 'fuel', 'bat', 'ign', 'inj']) put(`d-${name}`, written(v[name], FACE[name].decimals));
    },
  },

  // next to nothing: the revs, a line that fills, six figures
  minimal: {
    get name() { return t('Minimal'); },
    marksShift: true,                     // the shift point is part of the drawing: it is drawn afresh when the point is moved
    build() {
      let ticks = '';
      for (let rpm = 0; rpm <= dash.top; rpm += 1000) {
        const x = 200 + 1200 * rpm / dash.top;
        ticks += `<line x1="${n2(x)}" y1="580" x2="${n2(x)}" y2="592" stroke="${INK.dim}" stroke-width="2"/><text x="${n2(x)}" y="622" class="d-num" font-size="20" fill="${INK.dim}" text-anchor="middle">${rpm / 1000}</text>`;
      }
      const shiftAt = 200 + 1200 * dash.shift / dash.top;
      return `<rect ${ALL} fill="#000"/>
        <text id="d-rpm" x="800" y="420" class="d-thin" font-size="360" text-anchor="middle">0</text>
        <text id="d-gear" x="1400" y="420" class="d-num" font-size="120" fill="${INK.dim}" text-anchor="end"></text>
        <text x="200" y="540" class="d-label" font-size="20">RPM</text>
        <rect x="200" y="558" width="1200" height="8" rx="4" fill="${INK.faint}"/>
        <rect id="d-rpm-line" x="200" y="558" width="0" height="8" rx="4" fill="${INK.bright}"/>
        <path d="M${n2(shiftAt)} 552l-9 -16h18z" fill="${INK.red}"/>${ticks}
        ${['lambda', 'map', 'oil', 'ect', 'fuel', 'bat'].map((name, i) => {
    const face = FACE[name], x = 250 + i * 220;
    return `<text x="${x}" y="712" class="d-label" font-size="18" text-anchor="middle">${face.label}</text>
          <text id="d-${name}" x="${x}" y="792" class="d-thin" font-size="78" text-anchor="middle">–</text>
          <text x="${x}" y="828" class="d-unit" font-size="20" text-anchor="middle">${face.unit}</text>`;
  }).join('')}`;
    },
    paint(v) {
      const rpm = v.rpm || 0, shifting = rpm >= dash.shift;
      put('d-rpm', written(v.rpm === undefined ? undefined : Math.round(rpm / 10) * 10, 0));
      attr('d-rpm', 'fill', shifting ? INK.red : INK.bright);
      attr('d-rpm-line', 'width', n2(1200 * share(rpm, 0, dash.top)));
      attr('d-rpm-line', 'fill', shifting ? INK.red : INK.bright);
      put('d-gear', v.gear >= 1 ? String(Math.round(v.gear)) : '');
      for (const name of ['lambda', 'map', 'oil', 'ect', 'fuel', 'bat']) put(`d-${name}`, written(v[name], FACE[name].decimals));
    },
  },
};
