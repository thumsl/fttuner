// fttune, part of the page
// The ECU's own oscilloscope: taking a capture of its two inputs, seeing it come in, and moving about in it.

import { $, api, app, fmt, post, sized } from './core.js';
import { t } from './i18n.js';

const RATES = [1000, 2500, 5000, 10000, 25000, 50000, 100000, 250000, 500000];
const inputs = () => [t('Crank trigger'), t('Cam sync')];         // the two inputs, named in the page's language
const LEFT = 46, RIGHT = 10, TOP = 8, BOTTOM = 22;        // the room round what a plot draws, px
const scope = {
  seen: null,              // the latest capture as the app tells of it, with all of it thinned: the timeline's picture
  detail: null,            // a stretch of it fetched finer, for the part that is looked at
  view: null,              // { start, length } in ms: the part the plots show
  coming: null,            // while a capture is taken: { asked: ms, window: what came so far, samples }
  ranges: [[-1, 1], [-1, 1]],   // the lowest and the highest of each input over the whole capture: the plots' scale
  at: null,                // the time under the pointer, ms
  why: null, busy: false, drag: null, asked: 0, timer: null, frame: 0,
};

const total = () => (scope.seen && scope.seen.window ? scope.seen.window.length_ms : 0);
const inner = () => Math.max(50, ($('scope-0').clientWidth || 900) - LEFT - RIGHT);
const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });

function say(text) {
  $('scope-said').textContent = text;
  $('scope-said').hidden = !text;
}

/** [lowest, highest] of one input in a stretch of samples, with a little room; a flat line gets a volt of it. */
function spread(data, index) {
  const channel = data && data.channels[index];
  const low = channel ? channel.values || channel.low : [], high = channel ? channel.values || channel.high : [];
  if (!low.length) return [-1, 1];
  let least = Infinity, most = -Infinity;
  for (let i = 0; i < low.length; i += 1) { if (low[i] < least) least = low[i]; if (high[i] > most) most = high[i]; }
  if (most - least < 0.5) return [least - 0.5, most + 0.5];
  const room = (most - least) * 0.06;
  return [least - room, most + room];
}

// ---- fetching -------------------------------------------------------------------------------------------------

async function load() {
  scope.why = null;
  scope.detail = null;
  try {
    const points = Math.max(600, Math.min(4000, Math.round(inner() * 2)));
    scope.seen = await api(`/api/scope?points=${points}`);
    if (scope.seen.none) scope.seen = null;                // no capture was taken yet
  } catch (error) {
    scope.seen = null;
    scope.why = error.status === 404 ? t('The fttune running behind this page is older than the page: start it again.') : null;
  }
  if (scope.seen && scope.seen.window) {
    scope.ranges = [spread(scope.seen.window, 0), spread(scope.seen.window, 1)];
    if (!scope.view || scope.view.of !== scope.seen.taken) scope.view = { start: 0, length: total(), of: scope.seen.taken };
  } else {
    scope.view = null;
  }
  render();
  finer();                                                 // if a part of it is looked at: that part finer
}

export async function openScope() {
  if (!scope.busy) await load();
}

/** Whether a fetched stretch holds all of the part looked at, with at least a place for every pixel of it. */
function enough(data) {
  const view = scope.view;
  if (!data || data.start_ms > view.start + 1e-6 || data.start_ms + data.length_ms < Math.min(total(), view.start + view.length) - 1e-3) return false;
  return Boolean(data.channels[0].values) || data.step_ms <= view.length / inner();
}

/** Fetch the part looked at finer than the whole capture has it, with as much again on either side for moving about. */
async function finer() {
  const view = scope.view;
  if (!view || !scope.seen || enough(scope.seen.window) || enough(scope.detail)) return;
  const start = Math.max(0, view.start - view.length), end = Math.min(total(), view.start + 2 * view.length);
  const asked = scope.asked += 1;
  try {
    const found = await api(`/api/scope?points=${Math.min(6000, Math.round(inner() * 2 * (end - start) / view.length))}&start=${start}&length=${end - start}`);
    if (asked === scope.asked && found.window) { scope.detail = found.window; paint(); }
  } catch { /* the whole capture's picture stays */ }
}

/** The samples to draw the part looked at from: the finer stretch where it reaches, the whole capture's otherwise. */
function source() {
  const view = scope.view, data = scope.detail, whole = scope.seen.window;
  const reaches = data && data.start_ms <= view.start + 1e-6 && data.start_ms + data.length_ms >= Math.min(total(), view.start + view.length) - 1e-3;
  return reaches && (data.channels[0].values || data.step_ms < whole.step_ms) ? data : whole;
}

// ---- moving about ---------------------------------------------------------------------------------------------

function look(start, length) {
  if (!scope.seen || scope.coming) return;
  const whole = total(), least = Math.min(whole, 24000 / scope.seen.rate);
  const long = Math.max(least, Math.min(whole, length));
  scope.view = { start: Math.max(0, Math.min(whole - long, start)), length: long, of: scope.seen.taken };
  paint();
  clearTimeout(scope.timer);
  scope.timer = setTimeout(finer, 70);
}

/** Show ``times`` as much (less than 1: look closer), the moment ``at`` staying where it is on the screen. */
function zoom(times, at = scope.view.start + scope.view.length / 2) {
  const view = scope.view, whole = total(), least = Math.min(whole, 24000 / scope.seen.rate);
  const long = Math.max(least, Math.min(whole, view.length * times));
  look(at - (at - view.start) * long / view.length, long);
}

const move = (share) => look(scope.view.start + scope.view.length * share, scope.view.length);

// ---- drawing --------------------------------------------------------------------------------------------------

/** Round steps (1, 2 or 5 times a power of ten) for about ``about`` marks along ``length``. */
function marks(from, length, about) {
  const rough = length / about, power = 10 ** Math.floor(Math.log10(rough)), part = rough / power;
  const step = power * (part < 1.5 ? 1 : part < 3.5 ? 2 : part < 7.5 ? 5 : 10);
  const found = [];
  for (let at = Math.ceil(from / step - 1e-9) * step; at <= from + length + step * 1e-6; at += step) found.push(at);
  return { found, decimals: Math.max(0, Math.min(4, -Math.floor(Math.log10(step) + 1e-9))) };
}

/** One input's samples between two times: a line through them, or a band from the lowest to the highest of each
 *  stretch where they were thinned, so that no peak is lost. */
function trace(ctx, data, index, x, y, from, to) {
  const channel = data.channels[index], every = Boolean(channel.values);
  const low = channel.values || channel.low, high = channel.values || channel.high, step = data.step_ms;
  if (!low || !low.length) return;
  const time = (i) => data.start_ms + (every ? i : i + 0.5) * step;
  const first = Math.max(0, Math.floor((from - data.start_ms) / step) - 1), last = Math.min(low.length - 1, Math.ceil((to - data.start_ms) / step) + 1);
  if (last < first) return;
  ctx.beginPath();
  for (let i = first; i <= last; i += 1) { if (i === first) ctx.moveTo(x(time(i)), y(high[i])); else ctx.lineTo(x(time(i)), y(high[i])); }
  if (!every) {
    for (let i = last; i >= first; i -= 1) ctx.lineTo(x(time(i)), y(low[i]));
    ctx.closePath();
    ctx.fill();
  }
  ctx.stroke();
  if (every && last > first && x(time(first + 1)) - x(time(first)) > 6) {       // few enough to tell apart: each sample is marked
    for (let i = first; i <= last; i += 1) { ctx.beginPath(); ctx.arc(x(time(i)), y(low[i]), 2, 0, Math.PI * 2); ctx.fill(); }
  }
}

function plot(index) {
  const { ctx, width, height } = sized($(`scope-${index}`));
  const coming = scope.coming, data = coming ? coming.window : scope.seen && scope.view ? source() : null;
  const view = coming ? { start: 0, length: coming.asked } : scope.view;
  if (!view) return;
  const wide = width - LEFT - RIGHT, deep = height - TOP - BOTTOM;
  const [least, most] = coming ? spread(data, index) : scope.ranges[index];
  const x = (ms) => LEFT + (ms - view.start) / view.length * wide;
  const y = (volts) => TOP + deep * (1 - (volts - least) / (most - least));
  ctx.font = '11px system-ui, sans-serif';
  ctx.lineWidth = 1;
  ctx.strokeStyle = app.colours.grid;
  ctx.fillStyle = app.colours.muted;
  const volts = marks(least, most - least, Math.max(3, Math.floor(deep / 34)));
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (const value of volts.found) {
    if (value > most) continue;
    ctx.beginPath(); ctx.moveTo(LEFT, Math.round(y(value)) + 0.5); ctx.lineTo(width - RIGHT, Math.round(y(value)) + 0.5); ctx.stroke();
    ctx.fillText(`${fmt(value, volts.decimals)} V`, LEFT - 6, y(value));
  }
  const times = marks(view.start, view.length, Math.max(3, Math.floor(wide / 110)));
  ctx.textBaseline = 'top';
  ctx.textAlign = 'center';
  times.found.forEach((value, place) => {
    if (value > view.start + view.length + 1e-9) return;
    ctx.beginPath(); ctx.moveTo(Math.round(x(value)) + 0.5, TOP); ctx.lineTo(Math.round(x(value)) + 0.5, TOP + deep); ctx.stroke();
    const label = `${fmt(value, times.decimals)}${place === 0 ? ' ms' : ''}`;
    const half = ctx.measureText(label).width / 2;
    ctx.fillText(label, Math.max(LEFT + half - 8, Math.min(width - half - 2, x(value))), TOP + deep + 6);
  });
  ctx.save();
  ctx.beginPath(); ctx.rect(LEFT, TOP, wide, deep); ctx.clip();
  if (data) {
    ctx.strokeStyle = app.colours.mark;
    ctx.fillStyle = app.colours.mark;
    ctx.lineWidth = 1.2;
    ctx.lineJoin = 'round';
    trace(ctx, data, index, x, y, view.start, view.start + view.length);
  }
  if (coming && coming.window) {                           // how far the capture has come
    const now = Math.round(x(coming.window.length_ms)) + 0.5;
    ctx.strokeStyle = app.colours.now; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(now, TOP); ctx.lineTo(now, TOP + deep); ctx.stroke();
  }
  const drag = scope.drag;
  if (drag && drag.how === 'pick') {
    ctx.fillStyle = app.colours.wash;
    ctx.fillRect(Math.min(drag.from, drag.to), TOP, Math.abs(drag.to - drag.from), deep);
  }
  if (scope.at != null && !coming && !drag) {
    const here = Math.round(x(scope.at)) + 0.5;
    ctx.strokeStyle = app.colours.axis; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(here, TOP); ctx.lineTo(here, TOP + deep); ctx.stroke();
  }
  ctx.restore();
}

/** The whole capture in a strip under the plots, with the part the plots show marked in it. */
function strip() {
  const { ctx, width, height } = sized($('scope-line'));
  const coming = scope.coming, data = coming ? coming.window : scope.seen && scope.seen.window;
  const whole = coming ? coming.asked : total();
  if (!whole) return;
  const wide = width - LEFT - RIGHT, x = (ms) => LEFT + ms / whole * wide, half = (height - 6) / 2;
  ctx.font = '11px system-ui, sans-serif';
  ctx.fillStyle = app.colours.muted;
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  ctx.fillText(t('All'), LEFT - 6, height / 2);
  if (data) {
    ctx.strokeStyle = app.colours.muted;
    ctx.lineWidth = 1;
    for (const index of [0, 1]) {
      const [least, most] = coming ? spread(data, index) : scope.ranges[index], top = 2 + index * (half + 2);
      ctx.save();
      ctx.beginPath(); ctx.rect(LEFT, top, wide, half); ctx.clip();
      trace(ctx, data, index, x, (volts) => top + half * (1 - (volts - least) / (most - least)), 0, whole);
      ctx.restore();
    }
  }
  if (coming || !scope.view) return;
  const from = x(scope.view.start), to = Math.max(from + 3, x(scope.view.start + scope.view.length));
  ctx.save();
  ctx.globalAlpha = 0.72;                                  // what is not shown lies under a veil
  ctx.fillStyle = app.colours.surface;
  ctx.fillRect(LEFT, 0, from - LEFT, height);
  ctx.fillRect(to, 0, width - RIGHT - to, height);
  ctx.restore();
  ctx.strokeStyle = app.colours.mark;
  ctx.lineWidth = 1.5;
  ctx.strokeRect(from + 0.75, 0.75, to - from - 1.5, height - 1.5);
}

/** What one input reads at a moment, from the samples that are drawn. */
function reading(index, at) {
  const data = source(), channel = data.channels[index], every = Boolean(channel.values);
  const low = channel.values || channel.low, high = channel.values || channel.high;
  const place = Math.max(0, Math.min(low.length - 1, every ? Math.round((at - data.start_ms) / data.step_ms) : Math.floor((at - data.start_ms) / data.step_ms)));
  if (!low.length) return '–';
  return low[place] === high[place] ? `${fmt(low[place], 2)} V` : t('{low} to {high}', { low: fmt(low[place], 2), high: `${fmt(high[place], 2)} V` });
}

function readout() {
  const box = $('scope-range'), view = scope.view, coming = scope.coming;
  if (coming) {
    box.textContent = t('{done} of {asked} ms came so far.', { done: fmt((coming.window ? coming.window.length_ms : 0), 0), asked: fmt(coming.asked, 0) });
  } else if (!view) {
    box.textContent = '';
  } else if (scope.at != null && !scope.drag) {
    const decimals = view.length < 5 ? 3 : view.length < 50 ? 2 : 1, [crank, cam] = inputs();
    box.innerHTML = `<b>${fmt(scope.at, decimals)} ms</b> · ${crank} ${reading(0, scope.at)} · ${cam} ${reading(1, scope.at)}`;
  } else {
    const all = view.length >= total() - 1e-6;
    box.textContent = `${all ? t('The whole capture.')
      : t('{from} to {to} ms of {total}.', { from: fmt(view.start, 1), to: fmt(view.start + view.length, 1), total: fmt(total(), 0) })} ` +
      t('Drag to move, scroll to look closer or wider, Shift-drag to pick a stretch.');
  }
}

function paint() {
  if (scope.frame) return;
  scope.frame = requestAnimationFrame(() => {
    scope.frame = 0;
    if (app.view !== 'scope' || $('scope-plots').hidden) return;
    plot(0);
    plot(1);
    strip();
    readout();
    const view = scope.view, whole = !view || view.length >= total() - 1e-6, can = Boolean(view) && !scope.coming;
    $('scope-whole').disabled = !can || whole;
    $('scope-out').disabled = !can || whole;
    $('scope-in').disabled = !can || view.length <= Math.min(total(), 24000 / scope.seen.rate) + 1e-9;
    $('scope-back').disabled = !can || view.start <= 1e-9;
    $('scope-on').disabled = !can || view.start + view.length >= total() - 1e-6;
  });
}

/** What one input shows, in a line: its range, and its teeth if a toothed wheel shows in it. */
function told(seen) {
  if (!seen || !seen.samples) return t('Nothing came for this input.');
  const parts = [t('{low} to {high}', { low: fmt(seen.lowest, 2), high: `${fmt(seen.highest, 2)} V` })];
  if (seen.signal) parts.push(seen.signal);
  if (seen.teeth >= 3 && seen.tooth_period_ms) {
    parts.push(t('{count} teeth, one every {ms} ms', { count: seen.teeth, ms: fmt(seen.tooth_period_ms.median, 3) }));
    if (seen.tooth_peak) parts.push(t('peaks {low} to {high} V', { low: fmt(seen.tooth_peak.lowest, 2), high: fmt(seen.tooth_peak.highest, 2) }));
    if (seen.gaps) {
      const count = seen.gaps, teeth = seen.teeth_between_gaps && seen.teeth_between_gaps.length
        ? [...new Set(seen.teeth_between_gaps)].reduce((a, b) => t('{a} or {b}', { a, b })) : null;
      if (teeth === null) parts.push(count === 1 ? t('{count} gap', { count }) : t('{count} gaps', { count }));
      else parts.push(count === 1 ? t('{count} gap, {teeth} teeth between two', { count, teeth }) : t('{count} gaps, {teeth} teeth between two', { count, teeth }));
    }
    if (seen.turns && seen.turns.length) parts.push(t('about {rpm} rpm', { rpm: seen.turns[Math.floor(seen.turns.length / 2)].rpm }));
  }
  return parts.join(' · ');
}

function render() {
  const seen = scope.seen, coming = scope.coming, info = app.info, there = info && info.connected;
  const shown = Boolean(coming || (seen && seen.samples));
  $('scope-plots').hidden = !shown;
  $('scope-empty').hidden = shown;
  $('scope-take').disabled = scope.busy || !there;
  inputs().forEach((name, index) => { $(`scope-name-${index}`).textContent = name; });
  if (coming) {
    $('scope-sub').textContent = t('Capturing {seconds} s at {rate} samples a second… the live values stop for that time.',
      { seconds: fmt(coming.asked / 1000, 2), rate: coming.rate.toLocaleString('en-US') });
    for (const index of [0, 1]) $(`scope-seen-${index}`).textContent = ' ';
  } else if (shown) {
    const facts = [t('Taken {when}', { when: seen.taken }),
      t('{count} samples at {rate} a second ({ms} ms)', { count: seen.samples.toLocaleString('en-US'), rate: seen.rate.toLocaleString('en-US'), ms: fmt(seen.seconds * 1000, 0) }),
      seen.engine_stopped ? t('engine stopped') : t('engine running')];
    if (!seen.left) facts.push(t('the ECU did not confirm leaving the oscilloscope mode'));
    if (seen.unbroken_runs > 1) facts.push(t('in {count} runs with breaks between', { count: seen.unbroken_runs }));
    $('scope-sub').textContent = facts.join(' · ');
    seen.channels.forEach((channel, index) => { $(`scope-seen-${index}`).textContent = told(channel.seen); });
  } else {
    $('scope-empty').textContent = scope.why || (!there ? t('No ECU is connected to take a capture from.')
      : seen ? t('The ECU answered with {count} bytes, but no samples could be read from them.', { count: seen.bytes })
        : [t('No capture yet.'), t('The ECU samples two of its inputs itself (what FT Manager calls its oscilloscope) and sends the samples; its live values stop for that time.'),
          t('On a real ECU the first capture is taken with the engine stopped, and fttune has to be started with --allow-writes.')].join(' '));
    $('scope-sub').textContent = t('The ECU’s own oscilloscope: its crank trigger and cam sync inputs, sampled by the ECU itself.');
  }
  paint();
}

// ---- taking a capture -----------------------------------------------------------------------------------------

async function take() {
  if (scope.busy) return;
  const seconds = Number($('scope-seconds').value.replace(',', '.')), rate = Number($('scope-rate').value);
  if (!(seconds >= 0.05 && seconds <= 5)) { say(t('A capture takes from 0.05 to 5 seconds.')); return; }
  scope.busy = true;
  scope.coming = { asked: seconds * 1000, rate, window: null };
  scope.at = null;
  say('');
  render();
  let over = false;
  const taken = post('/api/scope', { seconds, rate }).then(() => null, (error) => error).finally(() => { over = true; });
  while (!over) {                                          // what came so far is drawn while the rest comes
    await Promise.race([taken, wait(110)]);
    if (over) break;
    try {
      const found = await api('/api/scope?coming=1');
      if (!over && found.capturing) { scope.coming.window = found.window; paint(); }
    } catch { /* an older fttune behind the page: the capture is drawn when it is whole */ }
  }
  const failed = await taken;
  scope.coming = null;
  scope.busy = false;
  if (failed) {
    say(/[.!?]$/.test(failed.message) ? failed.message : `${failed.message}.`);
    render();
    return;
  }
  scope.view = null;
  await load();
}

// ---- the mouse, the wheel and the keys ------------------------------------------------------------------------

function wirePlot(index) {
  const canvas = $(`scope-${index}`);
  const timeAt = (event) => {
    const box = canvas.getBoundingClientRect();
    return scope.view.start + (event.clientX - box.left - LEFT) / (box.width - LEFT - RIGHT) * scope.view.length;
  };
  canvas.addEventListener('mousedown', (event) => {
    if (!scope.view || scope.coming || event.button !== 0) return;
    const box = canvas.getBoundingClientRect(), px = event.clientX - box.left;
    scope.drag = event.shiftKey
      ? { how: 'pick', from: px, to: px, box, view: scope.view }
      : { how: 'move', x: event.clientX, box, view: scope.view };
    document.body.classList.add('grabbing');
    event.preventDefault();
  });
  canvas.addEventListener('mousemove', (event) => {
    if (!scope.view || scope.coming || scope.drag) return;
    const at = timeAt(event);
    scope.at = at >= scope.view.start && at <= scope.view.start + scope.view.length ? at : null;
    paint();
  });
  canvas.addEventListener('mouseleave', () => { scope.at = null; paint(); });
  canvas.addEventListener('wheel', (event) => {
    if (!scope.view || scope.coming) return;
    event.preventDefault();
    const pixels = event.deltaMode === 1 ? 16 : 1;         // a mouse wheel that counts lines
    if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) move(event.deltaX * pixels / inner());
    else zoom(Math.exp(event.deltaY * pixels * (event.ctrlKey ? 0.012 : 0.0025)), timeAt(event));
  }, { passive: false });
  canvas.addEventListener('dblclick', (event) => { if (scope.view && !scope.coming) zoom(event.shiftKey ? 2.5 : 0.4, timeAt(event)); });
}

function wireStrip() {
  const canvas = $('scope-line');
  const place = (event) => {
    const box = canvas.getBoundingClientRect(), wide = box.width - LEFT - RIGHT, px = event.clientX - box.left;
    const from = LEFT + scope.view.start / total() * wide, to = LEFT + (scope.view.start + scope.view.length) / total() * wide;
    return { box, px, at: (px - LEFT) / wide * total(), how: Math.abs(px - from) <= 5 ? 'from' : Math.abs(px - to) <= 5 ? 'to' : px > from && px < to ? 'slide' : 'jump' };
  };
  canvas.addEventListener('mousedown', (event) => {
    if (!scope.view || scope.coming || event.button !== 0) return;
    const found = place(event), view = scope.view;
    if (found.how === 'jump') look(found.at - view.length / 2, view.length);      // a click beside the part shown brings it there
    scope.drag = { how: found.how === 'jump' ? 'slide' : found.how, box: found.box, grip: found.how === 'jump' ? scope.view.length / 2 : found.at - view.start, view: scope.view };
    document.body.classList.add('grabbing');
    event.preventDefault();
  });
  canvas.addEventListener('mousemove', (event) => {
    if (!scope.view || scope.coming || scope.drag) return;
    const how = place(event).how;
    canvas.style.cursor = how === 'from' || how === 'to' ? 'ew-resize' : how === 'slide' ? 'grab' : 'pointer';
  });
  canvas.addEventListener('wheel', (event) => {
    if (!scope.view || scope.coming) return;
    event.preventDefault();
    const pixels = event.deltaMode === 1 ? 16 : 1;
    if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) look(scope.view.start + event.deltaX * pixels / inner() * total(), scope.view.length);
    else zoom(Math.exp(event.deltaY * pixels * (event.ctrlKey ? 0.012 : 0.0025)));
  }, { passive: false });
}

export function wireScope() {
  $('scope-rate').innerHTML = RATES.map((rate) => `<option value="${rate}"${rate === 50000 ? ' selected' : ''}>${rate.toLocaleString('en-US')}</option>`).join('');
  $('scope-take').addEventListener('click', take);
  $('scope-whole').addEventListener('click', () => look(0, total()));
  $('scope-in').addEventListener('click', () => zoom(0.5));
  $('scope-out').addEventListener('click', () => zoom(2));
  $('scope-back').addEventListener('click', () => move(-0.5));
  $('scope-on').addEventListener('click', () => move(0.5));
  wirePlot(0);
  wirePlot(1);
  wireStrip();
  window.addEventListener('mousemove', (event) => {
    const drag = scope.drag;
    if (!drag) return;
    const wide = drag.box.width - LEFT - RIGHT, px = event.clientX - drag.box.left;
    if (drag.how === 'move') look(drag.view.start - (event.clientX - drag.x) / wide * drag.view.length, drag.view.length);
    else if (drag.how === 'pick') { drag.to = Math.max(LEFT, Math.min(drag.box.width - RIGHT, px)); paint(); }
    else {
      const at = (px - LEFT) / wide * total(), end = drag.view.start + drag.view.length;
      if (drag.how === 'slide') look(at - drag.grip, drag.view.length);
      else if (drag.how === 'from') look(Math.min(at, end), end - Math.min(at, end));
      else look(drag.view.start, at - drag.view.start);
    }
  });
  window.addEventListener('mouseup', () => {
    const drag = scope.drag;
    if (!drag) return;
    scope.drag = null;
    document.body.classList.remove('grabbing');
    if (drag.how === 'pick' && Math.abs(drag.to - drag.from) >= 6) {
      const wide = drag.box.width - LEFT - RIGHT, a = Math.min(drag.from, drag.to) - LEFT, b = Math.max(drag.from, drag.to) - LEFT;
      look(drag.view.start + drag.view.length * Math.max(0, a) / wide, drag.view.length * (b - Math.max(0, a)) / wide);
    } else {
      paint();
    }
  });
  document.addEventListener('keydown', (event) => {
    if (app.view !== 'scope' || !scope.view || scope.coming || event.metaKey || event.ctrlKey || event.altKey) return;
    const where = event.target instanceof Element ? event.target : null;
    if ((where && where.closest('input, select, textarea, [contenteditable]')) || !$('sheet').hidden) return;
    const view = scope.view;
    const does = {
      ArrowLeft: () => move(event.shiftKey ? -1 : -0.2), ArrowRight: () => move(event.shiftKey ? 1 : 0.2),
      '+': () => zoom(0.5, scope.at ?? undefined), '=': () => zoom(0.5, scope.at ?? undefined),
      '-': () => zoom(2, scope.at ?? undefined), _: () => zoom(2, scope.at ?? undefined),
      0: () => look(0, total()), Home: () => look(0, view.length), End: () => look(total(), view.length),
    }[event.key];
    if (!does) return;
    event.preventDefault();
    does();
  });
  window.addEventListener('resize', () => { if (app.view === 'scope') paint(); });
}
