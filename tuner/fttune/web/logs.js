// fttune, part of the page
// The logs view: FT Manager log files, their channels stacked over one time axis and moved about in as a capture of
// the Scope view is (timeline.js), with a strip of the whole log under them; what cut the engine as one strip; and a
// layer over the view while a log is being opened, with a way to stop that. The strips share the height the view
// has, each channel in a colour of its own: none lies out of sight, and nothing here scrolls up or down.

import { $, api, app, esc, fmt, niceTicks, sized, withLanguage, withUnit } from './core.js';
import { t } from './i18n.js';
import { TAGS } from './tables.js';
import { busyWith, hideNotice, notify, openTuneFile } from './menu.js';
import { matches } from './search.js';
import { route } from './app.js';
import { grip, gripCursor, wheelSays } from './timeline.js';

export const LOG_FIRST = [24, 0, 1, 231, 55, 25];      // shown first when a log has them: speed, throttle, pressure, lambda, advance, injection

const CUTS = 'cuts';                   // the cut channels as one, where a channel's number goes
const OVERVIEW = 24;                   // the strip of the whole log draws engine speed where the log has it
const HANDFUL = 6;                     // no closer than this many readings of the fastest channel shown
// a hue for each cause of a cut, in the order they first cut (several hues apart, not one ramp: UI.md): the warm ones
// first, which no channel's line has (theirs are the page's --line-1 to 6); a log with more causes goes on to others
const CUT_HUES = ['#e34948', '#eb6834', '#d99a00', '#a8552d', '#c2255c', '#8e44ad', '#1f9fb4', '#2ca25f', '#5e4fa2', '#3288bd'];
// How high a strip is, in px. A measured channel is given what the view has, shared alike, and no more than TALLEST;
// what says little by its height (a switch, a state, the cuts) takes LOW. Where that leaves a measured one less
// than ROOMY, the strips are "tight": a low strip takes LOW_TIGHT (the cuts CUTS_TIGHT: their causes are named in
// it), and a name has less room above its line (HEAD_TIGHT for HEAD), or none in a strip lower than OVER, where it
// lies over the line.
const TALLEST = 200, ROOMY = 64, LOW = 54, LOW_TIGHT = 22, CUTS_TIGHT = 38, HEAD = 26, HEAD_TIGHT = 17, OVER = 38;

// whole: the readings of the channels shown over the whole log, thinned ({from, to, series: Map id -> series}): what
// the strip of the whole is drawn from, and the strips while nothing finer is there. detail: the part looked at, and as
// much again on either side, fetched finer a moment after the last move. range: the part looked at, in seconds.
// hues: which of the colours each channel shown has (id -> its place among app.colours.lines). tight: see ROOMY.
export const logs = { list: null, folder: null, file: null, summary: null, picked: [], cutsOn: false, range: null,
  whole: null, detail: null, strips: [], hover: null, drag: null, asked: 0, finer: 0, timer: 0, frame: 0, opening: null,
  hues: new Map(), tight: false };

export function logMessage(text) {
  $('strips').hidden = true;
  $('log-tools').hidden = true;
  $('log-empty').hidden = !text;
  $('log-empty').textContent = text || '';
}

export async function openLogs(wanted) {
  if (!logs.list) {
    try {
      const listed = await api('/api/logs');
      logs.list = listed.logs;
      logs.folder = listed.folder;
    } catch {
      logs.list = [];
    }
    renderLogList();
  }
  const file = logs.list.some((entry) => entry.file === wanted) ? wanted : logs.file || (logs.list[0] && logs.list[0].file);
  if (!file) {
    $('log-title').textContent = t('Logs');
    $('log-sub').textContent = '';
    $('log-channels').innerHTML = '';
    logMessage(`${logs.folder ? t('There are no FT Manager log files (.ftml) in {folder}.', { folder: logs.folder }) : t('No folder of log files was given.')} ${
      t('Open one from the menu beside the name at the top, or drop it anywhere on this page.')}`);
    return;
  }
  if (file !== logs.file && !(logs.opening && logs.opening.file === file)) await openLog(file); else { fit(); drawStrips(); }
}

export function renderLogList() {
  const current = logs.opening ? logs.opening.file : logs.file;
  $('log-list').innerHTML = logs.list && logs.list.length ? `<h3>${t('Log files')} <span class="quiet">${logs.list.length}</span></h3>` + logs.list.map((entry) =>
    `<button type="button" data-file="${esc(entry.file)}"${entry.file === current ? ' aria-current="true"' : ''}>${esc(entry.file.replace(/\.ftml$/i, ''))}` +
    `<small>${fmt(entry.bytes / 1e6, 1)} MB${entry.ecu ? ` · ${t('from the ECU')}` : entry.added ? ` · ${t('opened here')}` : ''}</small></button>`).join('') : '';
}

/** Hand log files picked or dropped on the page to the app, and show the last one. */
export async function addLogFiles(files) {
  const problems = [];
  if (!files.length) return;
  hideNotice();
  let last = null;
  await busyWith(files.length === 1 ? t('Opening {name}…', { name: files[0].name }) : t('Opening {count} log files…', { count: files.length }), async () => {
    for (const file of files) {
      try {
        const reply = await fetch(`/api/logs/add?name=${encodeURIComponent(file.name)}`,
          { method: 'POST', headers: withLanguage({ 'Content-Type': 'application/octet-stream' }), body: file });
        const answer = await reply.json();
        if (!reply.ok) throw new Error(answer.error || t('error {status}', { status: reply.status }));
        last = answer.file;
      } catch (error) {
        problems.push(error instanceof TypeError ? t('{name} could not be handed to fttune (is it still running?).', { name: file.name }) : `${error.message}.`);
      }
    }
  });
  if (problems.length) notify(problems.join(' '));
  if (!last && !problems.length) return;
  logs.list = null;                                    // the list has changed: fetch it again
  if (last) logs.file = null;
  const target = last ? `#logs/${encodeURIComponent(last)}` : '#logs';
  if (window.location.hash === target) route(); else window.location.hash = target;
}

// ---- the layer over the view while a log is being opened -------------------------------------------------------

/** Lay the layer over the log on show: what is being opened, how far (``share`` from 0 to 1, where there is a
 *  measure), and what Cancel (or Escape) does. Nothing under it moves; it is blurred. ``ecu``: it is laid for a
 *  log being read out of the ECU (ecu-logs.js lifts that one), not for a log file being opened. */
export function showLoading({ what, doing = '', share = null, cancel, ecu = false }) {
  const layer = $('log-loading');
  layer.querySelector('.what').textContent = what;
  layer.querySelector('.doing').textContent = doing;
  layer.querySelector('.meter').style.visibility = share == null ? 'hidden' : 'visible';
  layer.querySelector('.meter span').style.width = `${Math.round(Math.max(0, Math.min(1, share || 0)) * 100)}%`;
  layer.cancel = cancel;
  if (ecu) layer.dataset.ecu = '1'; else delete layer.dataset.ecu;
  layer.hidden = false;
}

export function hideLoading() {
  const layer = $('log-loading');
  layer.hidden = true;
  layer.cancel = null;
  delete layer.dataset.ecu;
}

export const loading = () => !$('log-loading').hidden;

/** The log on show stays as it was: the address says it again, its row is marked again. */
function putBack() {
  history.replaceState(null, '', logs.file ? `#logs/${encodeURIComponent(logs.file)}` : '#logs');
  renderLogList();
}

// ---- opening a log -----------------------------------------------------------------------------------------------

const seriesOf = (file, ids, from, to, points, signal) => api(`/api/log/series?file=${encodeURIComponent(file)}&channels=${ids.join(',')}` +
  `&start=${from}&end=${to}&points=${Math.round(points)}`, signal ? { signal } : {});

const width = () => Math.max(300, ($('strips').clientWidth || 900) - 28);

/** What is fetched for a log: the channels ticked, the one the strip of the whole draws, and the cuts if ticked. */
function wanted(summary, picked, cutsOn) {
  const ids = [...picked], has = new Set(summary.channels.filter((channel) => channel.samples).map((channel) => channel.id));
  const overview = has.has(OVERVIEW) ? OVERVIEW : picked[0];
  if (overview != null && !ids.includes(overview)) ids.push(overview);
  if (cutsOn) ids.push(CUTS);
  return ids;
}

const byId = (answer) => new Map(answer.series.map((series) => [series.id, series]));

/** Open a log under the layer; the one on show stays until this one can be shown, and stays if it is cancelled.
 *  ``again``: the same log read again in place (made again with another tune): the part looked at and the
 *  channels ticked stay, and no layer is laid. */
export async function openLog(file, { again = false } = {}) {
  if (logs.opening) logs.opening.controller.abort();
  const controller = new AbortController(), opening = { file, controller };
  logs.opening = opening;
  const name = file.replace(/\.ftml$/i, '');
  if (!again) {
    renderLogList();
    showLoading({ what: t('Opening {name}…', { name }), doing: t('Reading the log file…'), cancel: () => controller.abort() });
  }
  let summary, whole, picked, cutsOn, range, hues;
  try {
    summary = await api(`/api/log?file=${encodeURIComponent(file)}`, { signal: controller.signal });
    const sampled = summary.channels.filter((channel) => channel.samples), has = new Set(sampled.map((channel) => channel.id));
    const keep = again && logs.file === file && logs.range;
    picked = keep ? logs.picked.filter((id) => has.has(id)) : LOG_FIRST.filter((id) => has.has(id));
    if (!keep && !picked.length) picked = sampled.filter((channel) => channel.kind === 'analog').slice(0, 4).map((channel) => channel.id);
    cutsOn = (keep ? logs.cutsOn : true) && summary.cuts.length > 0;
    hues = keep ? logs.hues : new Map();
    range = keep ? [Math.max(summary.start_s, logs.range[0]), Math.min(summary.end_s, logs.range[1])] : [summary.start_s, summary.end_s];
    if (!again) showLoading({ what: t('Opening {name}…', { name }), doing: t('Reading its channels…'), cancel: () => controller.abort() });
    const ids = wanted(summary, picked, cutsOn);
    whole = ids.length ? { from: summary.start_s, to: summary.end_s,
      series: byId(await seriesOf(file, ids, summary.start_s, summary.end_s, width() * 2, controller.signal)) } : null;
  } catch (error) {
    if (logs.opening !== opening) return;               // another log was asked for meanwhile
    logs.opening = null;
    if (!again) hideLoading();
    if (error.name !== 'AbortError') notify(t('This log could not be read: {why}.', { why: error.message }));
    if (!again) putBack();
    return;
  }
  if (logs.opening !== opening) return;
  logs.opening = null;
  Object.assign(logs, { file, summary, picked, cutsOn, range, whole, hues, detail: null, hover: null, drag: null });
  colour();
  renderLogList();
  $('log-title').textContent = name;
  $('log-sub').classList.remove('noted');
  $('log-sub').textContent = logFacts(summary);
  renderLogChannels();
  layout();
  if (!again) hideLoading();
  finer();
}

/** The line under a log's title: what recorded it, when, how long, with which tune. A log read out of an ECU's own
 memory holds no clock time: its time is when it was read out, and what made the file is fttune, not FT Manager. */
export function logFacts(summary) {
  const when = summary.recorded && summary.recorded.slice(0, 16);
  return [summary.unit, !summary.from_ecu && summary.firmware && t('firmware {version}', { version: summary.firmware }),
    when && (summary.from_ecu ? t('read from the ECU {when}', { when }) : t('recorded {when}', { when })),
    `${fmt(summary.duration_s, 1)} s`, summary.tune && t('tune “{name}”', { name: summary.tune })].filter(Boolean).join(' · ');
}

/** Save the log on show as a file: the very bytes it is, an FT Manager log file (.ftml). */
export function saveLog() {
  if (!logs.file) { notify(t('Open a log first: the log on show is what is saved.')); return; }
  const link = document.createElement('a');
  link.href = `/api/log/file?file=${encodeURIComponent(logs.file)}`;
  link.download = /\.ftml$/i.test(logs.file) ? logs.file : `${logs.file}.ftml`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

export function renderLogChannels() {
  const summary = logs.summary;
  if (!summary) { $('log-channels').innerHTML = ''; return; }
  const filter = $('log-search').value.trim().toLowerCase();
  const picked = new Set(logs.picked);
  const row = (channel) => `<label title="${t('{key}, channel {id}, every {ms} ms', { key: esc(channel.key), id: channel.id, ms: channel.every_ms })}">
    <input type="checkbox" value="${channel.id}"${picked.has(channel.id) ? ` checked style="accent-color:${lineToken(channel.id)}"` : ''}>
    <span class="name">${esc(channel.label)}${channel.hidden ? TAGS.extra : ''}</span><span class="more">${esc(channel.unit)}</span></label>`;
  const wantedHere = summary.channels.filter((channel) => channel.samples && matches(filter, [channel.label, channel.key], channel.hidden ? ['extra'] : []));
  const measured = wantedHere.filter((channel) => channel.kind === 'analog'), flags = wantedHere.filter((channel) => channel.kind !== 'analog');
  const cut = summary.cuts.length;
  const cuts = matches(filter, [t('Cuts'), 'cuts'], []) ? `<label class="cuts-entry" data-tip="${esc(cut ? t('Everything that cut the engine, in one strip: what cut, how much and for how long')
    : t('Nothing cut the engine during this log'))}"><input type="checkbox" value="${CUTS}" style="accent-color:${CUT_HUES[0]}"${logs.cutsOn ? ' checked' : ''}${cut ? '' : ' disabled'}>
    <span class="name">${t('Cuts')}</span><span class="more">${cut ? (cut === 1 ? t('1 cause') : t('{count} causes', { count: cut })) : t('none')}</span></label>` : '';
  $('log-channels').innerHTML = cuts + (measured.length ? `<h3>${t('Measured')} <span class="quiet">${measured.length}</span></h3>${measured.map(row).join('')}` : '') +
    (flags.length ? `<h3>${t('Switches and states')} <span class="quiet">${flags.length}</span></h3>${flags.map(row).join('')}` : '') ||
    `<p class="sub" style="padding:12px 8px">${t('No channel matches.')}</p>`;
}

/** Fetch the whole log's readings of what is shown again (other channels ticked, another width), and draw them. */
export async function fetchLogSeries() {
  const summary = logs.summary;
  if (!summary) return;
  if (!logs.picked.length && !logs.cutsOn) {
    logs.whole = null;
    logMessage(t('Tick a channel on the left to see it.'));
    return;
  }
  const asked = logs.asked += 1;
  let answer;
  try {
    answer = await seriesOf(logs.file, wanted(summary, logs.picked, logs.cutsOn), summary.start_s, summary.end_s, width() * 2);
  } catch (error) {
    if (asked === logs.asked) logMessage(t('The readings could not be fetched: {why}.', { why: error.message }));
    return;
  }
  if (asked !== logs.asked) return;                    // a newer question is on its way
  logs.whole = { from: summary.start_s, to: summary.end_s, series: byId(answer) };
  logs.detail = null;
  layout();
  finer();
}

// ---- what is drawn from ------------------------------------------------------------------------------------------

/** Whether fetched readings hold all of the part looked at, finely enough for every pixel of it. */
function enough(data) {
  const [from, to] = logs.range, span = to - from;
  if (!data || data.from > from + 1e-9 || data.to < to - 1e-9) return false;
  for (const series of data.series.values()) {
    if (series.kind === CUTS || !series.values.length || series.values.length >= series.samples) continue;
    if (series.values.length * span / Math.max(1e-9, data.to - data.from) < width()) return false;
  }
  return true;
}

/** Fetch the part looked at finer than the whole log has it, with as much again on either side for moving about. */
async function finer() {
  if (!logs.summary || !logs.whole || enough(logs.whole) || enough(logs.detail)) return;
  const [from, to] = logs.range, span = to - from, summary = logs.summary;
  const start = Math.max(summary.start_s, from - span), end = Math.min(summary.end_s, to + span);
  const asked = logs.finer += 1, file = logs.file;
  try {
    const answer = await seriesOf(file, wanted(summary, logs.picked, logs.cutsOn), start, end, Math.min(5000, width() * 2 * (end - start) / span));
    if (asked === logs.finer && file === logs.file) { logs.detail = { from: start, to: end, series: byId(answer) }; paint(); }
  } catch { /* the whole log's readings stay */ }
}

/** The readings to draw one channel from: the finer ones where they reach over the part looked at, else the whole's. */
function source(id) {
  const [from, to] = logs.range, detail = logs.detail;
  if (detail && detail.from <= from + 1e-9 && detail.to >= to - 1e-9 && detail.series.has(id)) return detail.series.get(id);
  return logs.whole ? logs.whole.series.get(id) : null;
}

// ---- moving about ------------------------------------------------------------------------------------------------

const span = () => logs.range[1] - logs.range[0];

/** The least part that may be looked at: a handful of readings of the fastest channel shown. */
function least() {
  const every = logs.summary.channels.filter((channel) => logs.picked.includes(channel.id)).map((channel) => channel.every_ms);
  return Math.min(logs.summary.end_s - logs.summary.start_s, Math.max(0.02, HANDFUL * Math.min(...every, 100) / 1000));
}

function look(from, length) {
  const summary = logs.summary;
  if (!summary || !logs.range) return;
  const whole = summary.end_s - summary.start_s, long = Math.max(least(), Math.min(whole, length));
  const start = Math.max(summary.start_s, Math.min(summary.end_s - long, from));
  logs.range = [start, start + long];
  paint();
  clearTimeout(logs.timer);
  logs.timer = setTimeout(finer, 70);
}

/** Show ``times`` as much (less than 1: look closer), the moment ``at`` staying where it is on the screen. */
function zoom(times, at = logs.range[0] + span() / 2) {
  const long = span() * times;
  look(at - (at - logs.range[0]) * long / span(), long);
}

const move = (share) => look(logs.range[0] + span() * share, span());

const whole = () => logs.summary && look(logs.summary.start_s, logs.summary.end_s - logs.summary.start_s);

// ---- drawing -----------------------------------------------------------------------------------------------------

const label = (id) => {
  const channel = logs.summary.channels.find((one) => one.id === id);
  return channel ? channel.label : String(id);
};

/** Give each channel shown a colour of its own, kept for as long as it is shown: the first one free when it is ticked,
 *  and once all are taken, the one the fewest have. What is no longer shown gives its colour back. */
function colour() {
  for (const id of [...logs.hues.keys()]) if (!logs.picked.includes(id)) logs.hues.delete(id);
  for (const id of logs.picked) {
    if (logs.hues.has(id)) continue;
    const taken = app.colours.lines.map(() => 0);
    for (const place of logs.hues.values()) taken[place] += 1;
    logs.hues.set(id, taken.indexOf(Math.min(...taken)));
  }
}

const lineColour = (id) => app.colours.lines[logs.hues.get(id)] || app.colours.mark;

/** The same colour as the page's styles name it: what a tick in the list wears, so that it follows the theme. */
const lineToken = (id) => (logs.hues.has(id) ? `var(--line-${logs.hues.get(id) + 1})` : '');

/** The hue of a cause of a cut: by the order in which the causes first cut in this log. */
function hue(cause) {
  const at = logs.summary.cuts.findIndex((cut) => cut.cause === cause);
  return CUT_HUES[(at < 0 ? CUT_HUES.length - 1 : at) % CUT_HUES.length];
}

/** Lay out a strip for each channel shown (the cuts first), the time axis and the strip of the whole log. */
function layout() {
  if (!logs.whole) { logMessage(t('Tick a channel on the left to see it.')); return; }
  const shown = [...(logs.cutsOn ? [CUTS] : []), ...logs.picked].filter((id) => logs.whole.series.has(id));
  const decimals = new Map(logs.summary.channels.map((channel) => [channel.id, channel.decimals]));
  $('strips').innerHTML = shown.map((id) => {
    const series = logs.whole.series.get(id);
    if (id === CUTS) {
      const causes = logs.summary.cuts.map((cut) => `<span class="cause"><i style="background:${hue(cut.cause)}"></i>${esc(cut.name)} ` +
        `<span class="unit">${fmt(cut.seconds, cut.seconds < 1 ? 2 : 1)} s</span>${(cut.why || []).length ? ` · ${esc(cut.why.join(', '))}` : ''}</span>`).join('');
      return `<div class="strip cuts"><div class="head"><span class="label">${t('Cuts')}</span><span class="causes">${causes}</span>` +
        '<span class="now"></span></div><canvas></canvas></div>';
    }
    return `<div class="strip${series.kind === 'analog' ? '' : ' flag'}"><div class="head">
    <span class="label">${esc(series.label)}</span><span class="unit">${esc(series.unit)}</span>
    <span class="span">${series.samples ? t('{low} to {high}', { low: fmt(series.min, decimals.get(id)), high: fmt(series.max, decimals.get(id)) }) : t('nothing recorded here')}</span>
    <span class="now"></span></div><canvas></canvas></div>`;
  }).join('') + `<div class="time-axis"><canvas class="ticks"></canvas><canvas class="overview" aria-label="${esc(t('The whole log, with the part shown above marked'))}"></canvas></div>`;
  const nodes = [...$('strips').querySelectorAll('.strip')];
  logs.strips = shown.map((id, i) => ({ id, decimals: decimals.get(id) || 0, node: nodes[i], canvas: nodes[i].querySelector('canvas'),
    now: nodes[i].querySelector('.now'), low: id === CUTS || logs.whole.series.get(id).kind !== 'analog' }));
  logs.axis = $('strips').querySelector('.time-axis .ticks');
  logs.overview = $('strips').querySelector('.time-axis .overview');
  $('strips').hidden = false;
  $('log-tools').hidden = false;
  $('log-empty').hidden = true;
  const [runFrom, runTo] = logs.summary.run;
  $('log-run').hidden = !(runTo > runFrom);
  fit();
  drawStrips();
}

/** Share the height the view has among the strips (see TALLEST), so that every one of them is in sight and nothing
 *  here scrolls up or down. Whether the strips are tight is kept for the drawing. */
function fit() {
  const box = $('strips'), stage = box.parentElement;
  if (box.hidden || !logs.strips.length || !stage.clientHeight) return;       // another view is on show: when this one is again
  const room = stage.getBoundingClientRect().bottom - parseFloat(getComputedStyle(stage).paddingBottom) - box.getBoundingClientRect().top -
    box.querySelector('.time-axis').offsetHeight - 1;
  const low = logs.strips.filter((strip) => strip.low), tall = logs.strips.length - low.length;
  logs.tight = tall ? (room - low.length * LOW) / tall < ROOMY : room < low.length * LOW;
  const lowHigh = (strip) => (!logs.tight ? LOW : strip.id === CUTS ? CUTS_TIGHT : LOW_TIGHT);
  let taken = 0;
  for (const strip of low) taken += lowHigh(strip);
  const less = tall || taken <= room ? 1 : room / taken;            // only low strips, and more of them than fit
  const high = tall ? Math.min(TALLEST, (room - taken) / tall) : 0;
  box.classList.toggle('tight', logs.tight);
  for (const strip of logs.strips) {
    strip.high = Math.max(1, Math.floor(strip.low ? lowHigh(strip) * less : high));
    strip.node.style.height = `${strip.high}px`;
    strip.node.classList.toggle('over', logs.tight && strip.high < OVER);
  }
}

/** Where what a strip draws begins: under the room its name has, or at its top where the name lies over the line. */
const headOf = (strip) => (!logs.tight ? HEAD : strip.high < OVER ? 0 : HEAD_TIGHT);

function paint() {
  if (logs.frame) return;
  logs.frame = requestAnimationFrame(() => { logs.frame = 0; drawStrips(); });
}

/** The first and the last index of ``seconds`` that a stretch from ``from`` to ``to`` needs, one more on either side. */
function within(seconds, from, to) {
  let low = 0, high = seconds.length;
  while (low < high) { const middle = (low + high) >> 1; if (seconds[middle] < from) low = middle + 1; else high = middle; }
  const first = Math.max(0, low - 1);
  low = first; high = seconds.length;
  while (low < high) { const middle = (low + high) >> 1; if (seconds[middle] <= to) low = middle + 1; else high = middle; }
  return [first, Math.min(seconds.length - 1, low)];
}

/** The cuts as bands over a strip's whole height, one for each stretch a cause cut without a break, at least 2 px
 *  wide so that a single reading shows: strong, with the per cent as the filled part from the bottom, in the strip of
 *  the cuts; faint, behind what another strip draws. */
function bands(ctx, runs, x, wide, top, height, strong) {
  ctx.globalAlpha = strong ? 0.2 : 0.12;
  for (const [from, to, cause] of stretches(runs)) {
    const a = x(from), b = Math.max(a + 2, x(to));
    if (b < 0 || a > wide) continue;
    ctx.fillStyle = hue(cause);
    ctx.fillRect(a, top, b - a, height - top);
  }
  if (strong) {
    ctx.globalAlpha = 0.9;
    for (const [from, to, cause, percent] of runs) {
      const a = x(from), b = Math.max(a + 1, x(to)), filled = Math.max(2, (height - top) * Math.min(100, percent) / 100);
      if (b < 0 || a > wide) continue;
      ctx.fillStyle = hue(cause);
      ctx.fillRect(a, height - filled, b - a, filled);
    }
  }
  ctx.globalAlpha = 1;
}

/** The stretches a cause cut without a break, whatever its per cent: [[from, to, cause]]. */
function stretches(runs) {
  const found = [];
  for (const [from, to, cause] of runs) {
    const last = found[found.length - 1];
    if (last && last[2] === cause && from - last[1] < 1e-6) last[1] = to; else found.push([from, to, cause]);
  }
  return found;
}

/** What set off the cut of a stretch, where the ECU noted it: the names of the events it noted as that cut began. */
function whyOf(cuts, [from, to, cause]) {
  const told = (cuts.why || []).find((why) => why.cause === cause && why.s >= from - 1e-6 && why.s < to);
  return told ? told.names.join(', ') : '';
}

/** Beside each cut the ECU noted a reason for, that reason in words, where there is the room: after its band, or
 *  before it; one that would lie on a band or on the words before it is left to the pointer and to the head. */
function reasons(ctx, cuts, x, wide, top) {
  ctx.font = '11px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.textBaseline = 'top';
  ctx.textAlign = 'left';
  ctx.fillStyle = app.colours.ink;
  const all = stretches(cuts.runs);
  let taken = 0;                                        // how far to the right the bands and the words reach so far
  all.forEach((stretch, at) => {
    const a = x(stretch[0]), b = Math.max(a + 2, x(stretch[1]));
    const words = b < 0 || a > wide ? '' : whyOf(cuts, stretch);
    if (words) {
      const long = ctx.measureText(words).width, next = all[at + 1] ? x(all[at + 1][0]) : Infinity;
      const left = b + 5 + long <= Math.min(wide, next - 5) ? b + 5 : a - 5 - long >= taken + 5 ? a - 5 - long : null;
      if (left != null) {
        ctx.fillText(words, left, top + 3);
        if (left > a) { taken = left + long; return; }
      }
    }
    taken = Math.max(taken, b);
  });
}

/** The cut at a moment, from the runs drawn: [cause, per cent, what set it off], or null. */
function cutAt(cuts, moment) {
  const run = cuts.runs.find(([from, to]) => moment >= from && moment < to);
  if (!run) return null;
  const stretch = stretches(cuts.runs).find(([from, to]) => moment >= from && moment < to);
  return [run[2], run[3], stretch ? whyOf(cuts, stretch) : ''];
}

export function drawStrips() {
  if (app.view !== 'logs' || !logs.range || !logs.strips.length || $('strips').hidden) return;
  const [from, to] = logs.range, colours = app.colours;
  const { ticks, decimals: tickDecimals } = niceTicks(from, to, 8);
  const inside = ticks.filter((tick) => tick >= from && tick <= to);
  const cuts = logs.cutsOn ? source(CUTS) : null;
  for (const strip of logs.strips) {
    const { ctx, width: wide, height } = sized(strip.canvas);
    const x = (moment) => (moment - from) / (to - from) * wide;
    const top = headOf(strip);                          // where a name has its own room, what is drawn begins under it
    ctx.lineWidth = 1;
    ctx.strokeStyle = colours.grid;
    ctx.beginPath();
    for (const tick of inside) { ctx.moveTo(Math.round(x(tick)) + 0.5, top); ctx.lineTo(Math.round(x(tick)) + 0.5, height); }
    ctx.stroke();
    strip.now.textContent = '';
    if (strip.id === CUTS) {
      if (cuts) {
        bands(ctx, cuts.runs, x, wide, top, height, true);
        if (top) reasons(ctx, cuts, x, wide, top);
      }
      if (logs.hover != null && !logs.drag) {
        const found = cuts && cutAt(cuts, logs.hover);
        if (found) strip.now.textContent = `${t('{name} {percent} %', { name: label(found[0]), percent: fmt(found[1], 0) })}${found[2] ? ` · ${found[2]}` : ''}`;
      }
    } else {
      if (cuts) bands(ctx, cuts.runs, x, wide, top, height, false);
      const series = source(strip.id), scale = logs.whole.series.get(strip.id), mine = lineColour(strip.id);
      if (series && series.samples && series.values.length) {
        const flat = scale.max === scale.min, low = height - 4, room = Math.max(1, low - top - 3);
        const y = (value) => (flat ? low - room / 2 : low - room * (value - scale.min) / (scale.max - scale.min));
        const steps = series.kind !== 'analog';
        const [first, last] = within(series.seconds, from, to);
        ctx.beginPath();
        for (let i = first; i <= last; i += 1) {
          if (i === first) { ctx.moveTo(x(series.seconds[i]), y(series.values[i])); continue; }
          if (steps) ctx.lineTo(x(series.seconds[i]), y(series.values[i - 1]));       // a switch holds its state until it changes
          ctx.lineTo(x(series.seconds[i]), y(series.values[i]));
        }
        ctx.strokeStyle = mine;
        ctx.lineWidth = height < 40 ? 1.5 : 2;
        ctx.lineJoin = ctx.lineCap = 'round';
        ctx.stroke();
        if (logs.hover != null && !logs.drag) {
          const index = nearest(series.seconds, logs.hover);
          ctx.beginPath();
          ctx.arc(x(series.seconds[index]), y(series.values[index]), height < 40 ? 3 : 4, 0, Math.PI * 2);
          ctx.fillStyle = mine;
          ctx.fill();
          ctx.strokeStyle = colours.surface;
          ctx.lineWidth = 2;
          ctx.stroke();
          strip.now.textContent = withUnit(fmt(series.values[index], strip.decimals), series.unit);
        }
      }
    }
    if (logs.drag && logs.drag.how === 'pick') {
      const a = x(Math.min(logs.drag.from, logs.drag.to)), b = x(Math.max(logs.drag.from, logs.drag.to));
      ctx.fillStyle = colours.wash;
      ctx.fillRect(a, top, b - a, height - top);
    } else if (logs.hover != null && !logs.drag) {
      ctx.strokeStyle = colours.axis;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(x(logs.hover)) + 0.5, top);
      ctx.lineTo(Math.round(x(logs.hover)) + 0.5, height);
      ctx.stroke();
    }
  }
  const { ctx, width: wide } = sized(logs.axis);
  ctx.fillStyle = colours.muted;
  ctx.font = '11px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.textBaseline = 'middle';
  // the moment under the pointer is said here, once for all the strips; a mark of the axis it would lie on gives way
  const pointed = logs.hover != null && !logs.drag ? `${fmt(logs.hover, 2)} s` : '';
  const long = pointed ? ctx.measureText(pointed).width + 12 : 0;
  const left = Math.max(0, Math.min(wide - long, (logs.hover - from) / (to - from) * wide - long / 2));
  for (const tick of inside) {
    const px = (tick - from) / (to - from) * wide, words = `${fmt(tick, tickDecimals)} s`, half = ctx.measureText(words).width / 2 + 4;
    if (pointed && px + half > left && px - half < left + long) continue;
    ctx.textAlign = px < 16 ? 'left' : px > wide - 16 ? 'right' : 'center';
    ctx.fillText(words, px, 12);
  }
  if (pointed) {
    ctx.fillStyle = colours.ink;
    ctx.beginPath();
    ctx.roundRect(left, 3, long, 18, 5);
    ctx.fill();
    ctx.fillStyle = colours.surface;
    ctx.textAlign = 'center';
    ctx.fillText(pointed, left + long / 2, 12.5);
  }
  drawOverview();
  const summary = logs.summary, all = from <= summary.start_s + 1e-9 && to >= summary.end_s - 1e-9;
  $('log-range').textContent = all ? t('The whole log') : t('{low} to {high}', { low: `${fmt(from, 2)} s`, high: `${fmt(to, 2)} s` });
  $('log-whole').disabled = all;
  $('log-out').disabled = all;
  $('log-in').disabled = span() <= least() + 1e-9;
  $('log-back').disabled = from <= summary.start_s + 1e-9;
  $('log-on').disabled = to >= summary.end_s - 1e-9;
}

/** The whole log in a strip under the time axis: engine speed (or the first channel shown), where it cut, and the
 *  part shown above framed, the rest under a veil. */
function drawOverview() {
  const canvas = logs.overview, summary = logs.summary;
  if (!canvas || !summary) return;
  const { ctx, width: wide, height } = sized(canvas), colours = app.colours;
  const start = summary.start_s, length = Math.max(1e-9, summary.end_s - start), x = (moment) => (moment - start) / length * wide;
  const id = logs.whole.series.has(OVERVIEW) ? OVERVIEW : logs.picked[0], series = logs.whole.series.get(id);
  if (logs.cutsOn && logs.whole.series.has(CUTS)) {
    for (const [from, to, cause] of logs.whole.series.get(CUTS).runs) {
      ctx.fillStyle = hue(cause);
      ctx.fillRect(x(from), height - 4, Math.max(2, x(to) - x(from)), 4);
    }
  }
  if (series && series.values.length) {
    const flat = series.max === series.min, y = (value) => (flat ? height / 2 : height - 7 - (height - 11) * (value - series.min) / (series.max - series.min));
    ctx.beginPath();
    series.seconds.forEach((moment, i) => { if (i === 0) ctx.moveTo(x(moment), y(series.values[i])); else ctx.lineTo(x(moment), y(series.values[i])); });
    ctx.strokeStyle = colours.muted;
    ctx.lineWidth = 1;
    ctx.stroke();
  }
  const a = x(logs.range[0]), b = Math.max(a + 3, x(logs.range[1]));
  ctx.save();
  ctx.globalAlpha = 0.72;                              // what is not shown lies under a veil
  ctx.fillStyle = colours.surface;
  ctx.fillRect(0, 0, a, height);
  ctx.fillRect(b, 0, wide - b, height);
  ctx.restore();
  ctx.strokeStyle = colours.mark;
  ctx.lineWidth = 1.5;
  ctx.strokeRect(a + 0.75, 0.75, b - a - 1.5, height - 1.5);
}

/** The reading nearest in time to a moment. */
export function nearest(seconds, moment) {
  let low = 0, high = seconds.length - 1;
  while (high - low > 1) {
    const middle = (low + high) >> 1;
    if (seconds[middle] <= moment) low = middle; else high = middle;
  }
  return high > low && Math.abs(seconds[high] - moment) < Math.abs(seconds[low] - moment) ? high : low;
}

/** The moment under the pointer, on a strip. */
function momentAt(event) {
  const first = logs.strips[0];
  if (!first || !logs.range) return null;
  const box = first.canvas.getBoundingClientRect();
  return logs.range[0] + (event.clientX - box.left) / box.width * span();
}

// ---- the mouse, the wheel and the keys ---------------------------------------------------------------------------

/** Where a press on the strip of the whole falls, and at which moment. */
function onOverview(event) {
  const box = logs.overview.getBoundingClientRect(), summary = logs.summary, length = summary.end_s - summary.start_s;
  const px = event.clientX - box.left, x = (moment) => (moment - summary.start_s) / length * box.width;
  return { box, at: summary.start_s + px / box.width * length, how: grip(px, x(logs.range[0]), x(logs.range[1])) };
}

export function wireLogs() {
  // a file dropped anywhere on the page is taken as a log (and the browser is kept from opening it itself)
  window.addEventListener('dragover', (event) => { event.preventDefault(); document.body.classList.add('dropping'); });
  window.addEventListener('dragleave', (event) => { if (!event.relatedTarget) document.body.classList.remove('dropping'); });
  window.addEventListener('drop', (event) => {
    event.preventDefault();
    document.body.classList.remove('dropping');
    const files = event.dataTransfer ? [...event.dataTransfer.files] : [];
    const tune = files.find((file) => /\.ftm$/i.test(file.name));       // a tune goes to the tables, anything else is taken as a log
    if (tune) openTuneFile(tune);
    const rest = files.filter((file) => file !== tune);
    if (rest.length) addLogFiles(rest);
  });
  // the layer over the view while a log is opened (laid over: nothing under it moves)
  const layer = document.createElement('div');
  layer.className = 'log-loading';
  layer.id = 'log-loading';
  layer.hidden = true;
  layer.innerHTML = `<div class="card" role="status" aria-live="polite"><p class="what"></p><p class="doing"></p>
    <div class="meter"><span></span></div><button type="button" class="ghost" data-tip="${esc(t('Stop opening it (Escape); the log on show stays'))}">${t('Cancel')}</button></div>`;
  document.querySelector('#view-logs .stage').append(layer);
  layer.querySelector('button').addEventListener('click', () => { if (layer.cancel) layer.cancel(); });
  // the tools for moving about, beside "The run" and the whole log, as the Scope view has them
  const nav = document.createElement('span');
  nav.className = 'seg log-nav';
  nav.setAttribute('role', 'group');
  nav.innerHTML = [['log-back', '←', 'Earlier (←, with Shift a whole screen)', 'Earlier'], ['log-on', '→', 'Later (→, with Shift a whole screen)', 'Later'],
    ['log-out', '−', 'Show more of it (−)', 'Show more'], ['log-in', '+', 'Look closer (+)', 'Look closer']]
    .map(([id, mark, tip, said]) => `<button id="${id}" type="button" data-tip="${esc(t(tip))}" aria-label="${esc(t(said))}">${mark}</button>`).join('');
  $('log-run').before(nav);
  $('log-whole').dataset.tip = t('The whole log (0)');
  $('log-back').addEventListener('click', () => move(-0.5));
  $('log-on').addEventListener('click', () => move(0.5));
  $('log-out').addEventListener('click', () => zoom(2));
  $('log-in').addEventListener('click', () => zoom(0.5));
  $('log-run').addEventListener('click', () => logs.summary && look(logs.summary.run[0], logs.summary.run[1] - logs.summary.run[0]));
  $('log-whole').addEventListener('click', whole);

  $('log-list').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-file]');
    if (button) window.location.hash = `#logs/${encodeURIComponent(button.dataset.file)}`;
  });
  $('log-search').addEventListener('input', renderLogChannels);
  $('log-channels').addEventListener('change', (event) => {
    if (event.target.value === CUTS) logs.cutsOn = event.target.checked;
    else {
      const id = Number(event.target.value);
      logs.picked = event.target.checked ? [...logs.picked, id] : logs.picked.filter((other) => other !== id);
      colour();
      event.target.style.accentColor = event.target.checked ? lineToken(id) : '';
    }
    fetchLogSeries();
  });
  const strips = $('strips');
  const watched = new ResizeObserver(() => { if (app.view === 'logs' && logs.range && !strips.hidden) { fit(); paint(); } });
  watched.observe(strips.parentElement);
  watched.observe(strips.parentElement.querySelector('.stage-head'));
  strips.addEventListener('mousedown', (event) => {
    if (!logs.range || event.button !== 0) return;
    if (event.target === logs.overview) {
      const found = onOverview(event);
      if (found.how === 'jump') look(found.at - span() / 2, span());        // a press beside the part shown brings it there
      logs.drag = { how: found.how === 'jump' ? 'slide' : found.how, box: found.box, grip: found.how === 'jump' ? span() / 2 : found.at - logs.range[0],
        range: [...logs.range] };
    } else if (event.target.closest('.strip canvas')) {
      const moment = momentAt(event);
      logs.drag = event.shiftKey ? { how: 'pick', from: moment, to: moment } : { how: 'move', x: event.clientX, box: logs.strips[0].canvas.getBoundingClientRect(), range: [...logs.range] };
    } else return;
    logs.hover = null;
    document.body.classList.add('grabbing');
    event.preventDefault();
  });
  strips.addEventListener('mousemove', (event) => {
    if (logs.drag || !logs.range) return;
    if (event.target === logs.overview) { logs.overview.style.cursor = gripCursor(onOverview(event).how); return; }
    const before = logs.hover;
    logs.hover = event.target.closest('.strip canvas') ? momentAt(event) : null;
    if (before !== logs.hover) paint();
  });
  strips.addEventListener('mouseleave', () => { if (!logs.drag) { logs.hover = null; paint(); } });
  strips.addEventListener('wheel', (event) => {
    if (!logs.range || !(event.target === logs.overview || event.target.closest('.strip canvas'))) return;
    event.preventDefault();
    const says = wheelSays(event), summary = logs.summary;
    if (event.target === logs.overview) {
      if (says.sideways != null) look(logs.range[0] + says.sideways / width() * (summary.end_s - summary.start_s), span()); else zoom(says.times);
    } else if (says.sideways != null) move(says.sideways / width());
    else zoom(says.times, momentAt(event));
  }, { passive: false });
  strips.addEventListener('dblclick', (event) => { if (logs.range && event.target.closest('.strip canvas')) zoom(event.shiftKey ? 2.5 : 0.4, momentAt(event)); });
  window.addEventListener('mousemove', (event) => {
    const drag = logs.drag;
    if (!drag) return;
    if (drag.how === 'move') look(drag.range[0] - (event.clientX - drag.x) / drag.box.width * (drag.range[1] - drag.range[0]), drag.range[1] - drag.range[0]);
    else if (drag.how === 'pick') { drag.to = momentAt(event); paint(); } else {
      const summary = logs.summary, at = summary.start_s + (event.clientX - drag.box.left) / drag.box.width * (summary.end_s - summary.start_s);
      const [start, end] = drag.range;
      if (drag.how === 'slide') look(at - drag.grip, end - start);
      else if (drag.how === 'from') look(Math.min(at, end), end - Math.min(at, end));
      else look(start, at - start);
    }
  });
  window.addEventListener('mouseup', () => {
    const drag = logs.drag;
    if (!drag) return;
    logs.drag = null;
    document.body.classList.remove('grabbing');
    if (drag.how === 'pick' && Math.abs(drag.to - drag.from) > span() * 0.01) look(Math.min(drag.from, drag.to), Math.abs(drag.to - drag.from));
    else paint();
  });
  document.addEventListener('keydown', (event) => {
    if (app.view !== 'logs' || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === 'Escape' && loading()) { event.preventDefault(); if ($('log-loading').cancel) $('log-loading').cancel(); return; }
    const where = event.target instanceof Element ? event.target : null;
    if (!logs.range || loading() || (where && where.closest('input, select, textarea, [contenteditable]')) || !$('sheet').hidden) return;
    const does = {
      ArrowLeft: () => move(event.shiftKey ? -1 : -0.2), ArrowRight: () => move(event.shiftKey ? 1 : 0.2),
      '+': () => zoom(0.5, logs.hover ?? undefined), '=': () => zoom(0.5, logs.hover ?? undefined),
      '-': () => zoom(2, logs.hover ?? undefined), _: () => zoom(2, logs.hover ?? undefined),
      0: whole, Home: () => look(logs.summary.start_s, span()), End: () => look(logs.summary.end_s, span()),
    }[event.key];
    if (!does) return;
    event.preventDefault();
    does();
  });
}

// ---- search everything ---------------------------------------------------------------------------
