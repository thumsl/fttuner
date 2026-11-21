// fttune, part of the page
// The logs view: FT Manager log files, their channels stacked over one time axis and moved about in as a capture of
// the Scope view is (timeline.js), with a strip of the whole log under them; what cut the engine as one strip; and a
// layer over the view while a log is being opened, with a way to stop that. The strips share the height the view
// has, each channel in a colour of its own: none lies out of sight, and nothing here scrolls up or down.

import { $, api, app, backend, esc, fmt, FONT, niceTicks, post, prefs, sized, store, withLanguage, withUnit } from './core.js';
import { t } from './i18n.js';
import { TAGS } from './tables.js';
import { busyWith, hideNotice, notify, openTuneFile } from './menu.js';
import { matches } from './search.js';
import { route } from './app.js';
import { grip, gripCursor, wheelSays } from './timeline.js';
import { hideTip } from './tips.js';
import { shownAs } from './units.js';
import { paintTunePanel, panelBands, tunePanelKey, tunePanelLog, tunePanelRange } from './tune-panel.js';

export const LOG_FIRST = [24, 0, 1, 231, 55, 25];      // shown first when a log has them: speed, throttle, pressure, lambda, advance, injection

const CUTS = 'cuts';                   // the cut channels as one, where a channel's number goes
const ESTIMATED = 70001;               // fttune's estimate of crank power (computed.py): where a log has it, it has the estimate
const TUNED = 'tune-tables';           // what folds the channels of the tune's tables in the list, as a family folds
const ESTIMATE_ROWS = [70001, 70002, 70003, 70004, 70005, 70007, 70008, 70009];        // the estimate's channels (not lambda error)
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
// (Only the cuts' strip keeps that room for its name: a channel's line takes the whole height of its strip, and its
// name, unit and range lie over the line.)
const TALLEST = 200, ROOMY = 64, LOW = 54, LOW_TIGHT = 22, CUTS_TIGHT = 38, HEAD = 26, HEAD_TIGHT = 17, OVER = 38;
const RESTS = 1 / 3;                   // a channel at nought for this share of its readings or more rests at nought
const STEPS = 10;                      // a strip's scale spans at least this many steps of the last decimal it is shown with
const NEAR = 5;                        // px either side of the cursor's line where a press takes the cursor away

// whole: the readings of the channels shown over the whole log, thinned ({from, to, series: Map id -> series}): what
// the strip of the whole is drawn from, and the strips while nothing finer is there. detail: the part looked at, and as
// much again on either side, fetched finer a moment after the last move. range: the part looked at, in seconds.
// hover: the moment under the pointer on a strip. cursor: the moment the cursor was put at (a press on a strip, or on
// a lowest or highest reading in a strip's head), whose readings are said while the pointer is not on a strip, and
// which zooming keeps in its place while it is in sight; near: the pointer is on its line (a press takes it away).
// hues: which of the colours each channel shown has (id -> its place among app.colours.lines). tight: see ROOMY.
// tab: which list of logs the sidebar shows, the ECU's ('ecu') or this computer's ('files'), as a person last chose;
// the ECU's is shown only while one is there (ecuThere, with ecuCount logs: ecu-logs.js keeps those). joined: the
// channels drawn in the strip of the one before them in ``picked`` (see groups).
export const logs = { list: null, folder: null, file: null, summary: null, picked: [], joined: new Set(), cutsOn: false, range: null,
  whole: null, detail: null, strips: [], hover: null, cursor: null, near: false, drag: null, asked: 0, finer: 0, timer: 0, frame: 0, opening: null,
  hues: new Map(), tight: false, tab: store.get('fttune-log-tab') === 'files' ? 'files' : 'ecu', ecuThere: false, ecuCount: 0,
  families: new Map(), familyOf: new Map(), unfolded: new Set(), held: null };   // (unfolded: the families listed one by one;
// held: the row ticked or let go of under the pointer, which keeps its place until the pointer leaves it)

const channelOf = (id) => (logs.summary ? logs.summary.channels.find((channel) => channel.id === id) : null);

/** The channels shown, as a view is kept (prefs: log_views): their numbers in the order of their strips, those drawn
 *  in another's strip, and whether the cuts' strip is shown. */
const viewNow = () => ({ channels: [...logs.picked], joined: logs.picked.filter((id) => logs.joined.has(id)),
  cuts: logs.cutsOn || !(logs.summary && logs.summary.cuts.length) });       // (a log where nothing cut leaves them as they were)

/** The channels shown are what the next log opens with (those of them it has): kept in this browser. */
export function remember() {
  store.set('fttune-log-channels', JSON.stringify(viewNow()));
}

function remembered() {
  try {
    const view = JSON.parse(store.get('fttune-log-channels') || 'null');
    return view && Array.isArray(view.channels) ? view : null;
  } catch {
    return null;
  }
}

/** Whether two channels are of a kind that one scale is right for: both measured, in one unit (a family, for ⊕). */
function sameScale(a, b) {
  const one = channelOf(a), other = channelOf(b);
  return Boolean(one && other && one.kind === 'analog' && other.kind === 'analog' && one.unit === other.unit);
}

/** The channels shown, as their strips: each a list of channels, those joined to a strip drawn in it. Any channels
 *  can share a strip (a person drags one onto another): on one scale where they share a unit, each on its own
 *  where they do not (see scaleOf). */
export function groups() {
  const found = [];
  for (const id of logs.picked) {
    const last = found[found.length - 1];
    if (last && logs.joined.has(id)) last.push(id); else found.push([id]);
  }
  return found;
}

/** A channel leaves its strip: one joined after it, where it was the strip's first, is the first in its place. */
function release(id) {
  const next = logs.picked[logs.picked.indexOf(id) + 1];
  if (!logs.joined.has(id) && next != null && logs.joined.has(next)) logs.joined.delete(next);
  logs.joined.delete(id);
}

/** The strip ⊕ draws a channel in: of the other strips of its unit, the one with a channel FT Manager lists nearest
 *  to it (it lists those of a kind one after the other: each cylinder's exhaust temperature, the O2 readings); or
 *  none. A unit alone does not tell: the engine's and the air's temperature are in °C too. */
function stripFor(id) {
  const order = new Map(logs.summary.channels.map((channel, at) => [channel.id, at]));
  const apart = (members) => Math.min(...members.map((other) => Math.abs(order.get(other) - order.get(id))));
  return groups().filter((members) => !members.includes(id) && members.every((other) => sameScale(other, id)))
    .sort((a, b) => apart(a) - apart(b))[0] || null;
}

/** Put a channel among those shown (ticking it if it was not): ``into`` a channel's strip, as its last; or before a
 *  channel's row (``before``; none: after all), in that channel's strip where ``inside``, else in a strip of its own.
 *  In a strip each line has a colour of its own. */
function place(id, { into = null, before = null, inside = false }) {
  if (id === into || id === before) return;
  if (logs.picked.includes(id)) release(id);
  logs.picked = logs.picked.filter((other) => other !== id);
  const members = into != null ? groups().find((group) => group.includes(into)) : null;
  const at = members ? logs.picked.indexOf(members[members.length - 1]) + 1 : before != null ? logs.picked.indexOf(before) : -1;
  logs.picked.splice(at < 0 ? logs.picked.length : at, 0, id);
  if (members || inside) logs.joined.add(id); else logs.joined.delete(id);
  colour();
  const theirs = (groups().find((group) => group.includes(id)) || []).filter((other) => other !== id).map((other) => logs.hues.get(other));
  if (!theirs.includes(logs.hues.get(id))) return;
  const taken = app.colours.lines.map(() => 0);
  for (const hue of logs.hues.values()) taken[hue] += 1;
  const free = taken.map((count, hue) => [count, hue]).filter(([, hue]) => !theirs.includes(hue)).sort((a, b) => a[0] - b[0]);
  if (free.length) logs.hues.set(id, free[0][1]);
}

// ---- families: channels FT Manager's keys make one of a kind but for a number ------------------------------------

/** What a family of channels is called: the name most of them have (FT Manager's names are not alike: "S Cil. 01"
 *  beside "Sonda cil 02"), the number that counts them written as their range ("Sonda cil 1–16"). */
function familyLabel(members) {
  const runs = (text) => text.match(/\d+/g) || [];
  const keyRuns = members.map((member) => runs(member.key));
  const at = Math.max(0, keyRuns[0].findIndex((run, i) => keyRuns.some((other) => other[i] !== run)));
  const numbers = keyRuns.map((found) => Number(found[at]));
  const range = members.length > 1 ? `${Math.min(...numbers)}–${Math.max(...numbers)}` : String(numbers[0]);
  const shapes = new Map();
  for (const member of members) {
    const shape = member.label.replace(/\d+/g, '#');
    shapes.set(shape, [...(shapes.get(shape) || []), member]);
  }
  const common = [...shapes.values()].sort((a, b) => b.length - a.length)[0];
  const labelRuns = common.map((member) => runs(member.label));
  const varying = labelRuns[0].findIndex((run, i) => labelRuns.some((other) => other[i] !== run));
  if (members.length === 1) return members[0].label;
  if (varying < 0) return `${common[0].label} ${range}`;
  let index = -1;
  return common[0].label.replace(/\d+/g, (run) => { index += 1; return index === varying ? range : run; });
}

/** The families of a log's channels: two or more with readings whose FT Manager key is the same but for a number
 *  (each cylinder's, each bank's, #1 and #2), of one unit and kind. Map key -> {key, ids (by their number), unit}. */
function familiesOf(channels) {
  const by = new Map();
  for (const channel of channels) {
    if (!channel.samples || channel.computed || !/\d/.test(channel.key)) continue;
    const key = `${channel.key.replace(/\d+/g, '#')}|${channel.unit}|${channel.kind}`;
    if (!by.has(key)) by.set(key, []);
    by.get(key).push(channel);
  }
  const found = new Map();
  for (const [key, members] of by) {
    if (members.length < 2) continue;
    const runs = members.map((member) => member.key.match(/\d+/g));
    const at = Math.max(0, runs[0].findIndex((run, i) => runs.some((other) => other[i] !== run)));
    const number = (member) => Number(member.key.match(/\d+/g)[at]);
    members.sort((a, b) => number(a) - number(b));
    found.set(key, { key, ids: members.map((member) => member.id), unit: members[0].unit });
  }
  return found;
}

/** The family a strip is, where it is a whole one and nothing else (shown as one row of the list), or null. */
function wholeFamily(members) {
  const family = logs.families.get(logs.familyOf.get(members[0]));
  return family && members.length === family.ids.length && members.every((id) => family.ids.includes(id)) ? family : null;
}

/** Show these channels (of a family) in one strip: in the strip some of the family is in already, else in a new one last. */
function showAll(ids) {
  const family = logs.families.get(logs.familyOf.get(ids[0])), kin = family ? family.ids : ids;
  const host = groups().filter((members) => members.some((id) => kin.includes(id)))
    .sort((a, b) => b.filter((id) => kin.includes(id)).length - a.filter((id) => kin.includes(id)).length)[0];
  const missing = ids.filter((id) => !logs.picked.includes(id));
  if (!missing.length) return;
  const first = host ? host[0] : missing[0];
  if (!host) place(first, { before: null });
  for (const id of missing) if (id !== first) place(id, { into: first });
}

/** Stop showing these channels. */
function hideAll(ids) {
  for (const id of ids) {
    if (!logs.picked.includes(id)) continue;
    release(id);
    logs.picked = logs.picked.filter((other) => other !== id);
  }
  colour();
}

/** ⊕: draw a channel in the strip stripFor gives it; ⊖ (``apart``): in a strip of its own, after the one it leaves. */
function join(id, apart = false) {
  const members = apart ? groups().find((group) => group.includes(id)) : stripFor(id);
  if (!members) return;
  if (!apart) { place(id, { into: members[0] }); return; }
  const after = groups()[groups().findIndex((group) => group.includes(id)) + 1];
  place(id, { before: after ? after[0] : null });
}

/** The two tabs over the lists of logs: one list in sight at a time, so that the channels under it keep the room.
 *  The ECU's tab waits, greyed, while no ECU is there; each tab counts its logs. */
export function paintLogTabs() {
  const tab = logs.ecuThere && logs.tab === 'ecu' ? 'ecu' : 'files';
  for (const button of $('log-tabs').querySelectorAll('button[data-tab]')) {
    const mine = button.dataset.tab === tab, ecu = button.dataset.tab === 'ecu';
    button.setAttribute('aria-selected', String(mine));
    button.tabIndex = mine ? 0 : -1;
    const count = ecu ? (logs.ecuThere ? logs.ecuCount : 0) : (logs.list ? logs.list.length : 0);
    button.querySelector('.quiet').textContent = count ? String(count) : '';
    if (ecu) {
      button.setAttribute('aria-disabled', String(!logs.ecuThere));
      button.dataset.tip = logs.ecuThere ? t('The logs the ECU keeps in its own memory') : t('No ECU is connected.');
    }
  }
  $('ecu-logs').hidden = tab !== 'ecu';
  $('log-list').hidden = tab !== 'files';
}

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
    $('log-rename').hidden = true;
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
  // (its tab says how many there are) each called as the program calls it, the mark of one read out of an ECU left out
  $('log-list').innerHTML = logs.list && logs.list.length ? logs.list.map((entry) =>
    `<button type="button" data-file="${esc(entry.file)}"${entry.file === current ? ' aria-current="true"' : ''}><span class="name">${esc(entry.name || entry.file.replace(/\.ftml$/i, ''))}</span>` +
    `<small>${fmt(entry.bytes / 1e6, 1)} MB${entry.ecu ? ` · ${t('from the ECU')}` : entry.added ? ` · ${t('opened here')}` : ''}</small></button>`).join('')
    : logs.list ? `<p class="none">${logs.folder ? t('There are no FT Manager log files (.ftml) in {folder}.', { folder: esc(logs.folder) }) : t('No folder of log files was given.')}</p>` : '';
  paintLogTabs();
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
        const reply = await fetch(backend(`/api/logs/add?name=${encodeURIComponent(file.name)}`),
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

/** The readings fetched, by channel, each in the unit it is shown in (units.js; ``display``: the log's summary's). */
const byId = (answer, display) => new Map(answer.series.map((series) => [series.id, inUnits(series, display)]));

function inUnits(series, display) {
  const view = series.kind === CUTS ? null : shownAs(series.unit, display);
  if (!view || view.unit === series.unit) return series;
  const { value } = view;
  return { ...series, unit: view.unit, values: series.values.map(value), min: value(series.min), max: value(series.max), mean: value(series.mean) };
}

/** Open a log under the layer; the one on show stays until this one can be shown, and stays if it is cancelled.
 *  ``again``: the same log read again in place (made again with another tune): the part looked at and the
 *  channels ticked stay, and no layer is laid. */
export async function openLog(file, { again = false } = {}) {
  if (logs.opening) logs.opening.controller.abort();
  const controller = new AbortController(), opening = { file, controller };
  logs.opening = opening;
  const listed = (logs.list || []).find((entry) => entry.file === file);
  const name = (listed && listed.name) || file.replace(/\.ftml$/i, '');
  if (!again) {
    renderLogList();
    showLoading({ what: t('Opening {name}…', { name }), doing: t('Reading the log file…'), cancel: () => controller.abort() });
  }
  let summary, whole, picked, joined, cutsOn, range, hues;
  try {
    summary = await api(`/api/log?file=${encodeURIComponent(file)}`, { signal: controller.signal });
    const sampled = summary.channels.filter((channel) => channel.samples), has = new Set(sampled.map((channel) => channel.id));
    // the same log again keeps what it showed; another opens with what the last showed (those channels it has), else
    // with the first ones (LOG_FIRST)
    const keep = again && logs.file === file && logs.range, last = keep ? null : remembered();
    const before = keep ? logs.picked : last ? last.channels : [];
    picked = before.filter((id) => has.has(id));
    joined = new Set((keep ? [...logs.joined] : last ? last.joined || [] : []).filter((id) => picked.includes(id)));
    if (!picked.length) picked = LOG_FIRST.filter((id) => has.has(id));
    if (!picked.length) picked = sampled.filter((channel) => channel.kind === 'analog').slice(0, 4).map((channel) => channel.id);
    cutsOn = (keep ? logs.cutsOn : last ? last.cuts !== false : true) && summary.cuts.length > 0;
    hues = keep ? logs.hues : new Map();
    range = keep ? [Math.max(summary.start_s, logs.range[0]), Math.min(summary.end_s, logs.range[1])] : [summary.start_s, summary.end_s];
    if (!again) showLoading({ what: t('Opening {name}…', { name }), doing: t('Reading its channels…'), cancel: () => controller.abort() });
    const ids = wanted(summary, picked, cutsOn);
    whole = ids.length ? { from: summary.start_s, to: summary.end_s,
      series: byId(await seriesOf(file, ids, summary.start_s, summary.end_s, width() * 2, controller.signal), summary.display) } : null;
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
  Object.assign(logs, { file, summary, picked, joined, cutsOn, range, whole, hues, detail: null, hover: null, drag: null,
    cursor: again && logs.file === file ? logs.cursor : null, name: summary.name || name, families: familiesOf(summary.channels) });
  logs.familyOf = new Map([...logs.families.values()].flatMap((family) => family.ids.map((id) => [id, family.key])));
  colour();
  renderLogList();
  $('log-title').textContent = logs.name;
  $('log-rename').hidden = false;
  $('log-sub').classList.remove('noted');
  $('log-sub').textContent = logFacts(summary);
  renderLogChannels();
  layout();
  if (!again) hideLoading();
  finer();
  tunePanelLog(file);                                   // the tune beside the log, where that is open (tune-panel.js)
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
  link.href = backend(`/api/log/file?file=${encodeURIComponent(logs.file)}`);
  link.download = `${(logs.name || logs.file.replace(/\.ftml$/i, '')).replace(/["/\\:*?<>|]/g, '')}.ftml`;     // as it is called
  document.body.appendChild(link);
  link.click();
  link.remove();
}

// ---- renaming the log on show --------------------------------------------------------------------------------------

/** The log's name becomes a box to type its new name in, in its place (nothing moves): Enter, or leaving the box,
 *  renames it; Escape leaves it as it was. Its file is renamed, so that it is called so everywhere. */
export function startRename() {
  const title = $('log-title');
  if (!logs.file || logs.opening || title.querySelector('input')) return;
  const was = logs.name || '';
  title.innerHTML = `<input class="log-title-input" value="${esc(was)}" aria-label="${esc(t('New name of the log'))}" maxlength="120" spellcheck="false">`;
  const box = title.querySelector('input'), file = logs.file;
  box.select();
  let done = false;
  const finish = async (keep) => {
    if (done) return;
    done = true;
    const wanted = box.value.trim();
    if (!keep || !wanted || wanted === was) { title.textContent = was; return; }
    title.textContent = wanted;                         // said at once; put back if it cannot be
    try {
      const answer = await post('/api/logs/rename', { file, name: wanted });
      await renamed(file, answer);
    } catch (error) {
      if (logs.file === file) title.textContent = logs.name;
      notify(/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
    }
  };
  box.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    finish(event.key === 'Enter');
  });
  box.addEventListener('blur', () => finish(true));
}

/** A log was renamed: its new file name wherever the old one was (the address, the lists, the ECU's list). */
async function renamed(old, answer) {
  if (logs.file === old) {
    Object.assign(logs, { file: answer.file, name: answer.name });
    $('log-title').textContent = answer.name;
    history.replaceState(null, '', `#logs/${encodeURIComponent(answer.file)}`);
  }
  try {
    const listed = await api('/api/logs');
    Object.assign(logs, { list: listed.logs, folder: listed.folder });
  } catch { /* the list is fetched again when next shown */ logs.list = null; }
  renderLogList();
  window.dispatchEvent(new CustomEvent('fttune-log-renamed', { detail: { old, file: answer.file } }));
}

// ---- views: channels saved to be shown together again ------------------------------------------------------------

const DEFAULT_VIEW = () => ({ name: t('Default'), channels: LOG_FIRST, joined: [], cuts: true, mine: false });

/** The views on offer: the first channels (LOG_FIRST), then those a person saved (prefs: log_views). */
const views = () => [DEFAULT_VIEW(), ...(prefs().log_views || []).map((view) => ({ ...view, mine: true }))];

/** Show a view's channels, those of them the log has, in its order and strips. */
function showView(view) {
  if (!logs.summary) return;
  const has = new Set(logs.summary.channels.filter((channel) => channel.samples).map((channel) => channel.id));
  logs.picked = view.channels.filter((id) => has.has(id));
  logs.joined = new Set((view.joined || []).filter((id) => logs.picked.includes(id)));
  logs.cutsOn = view.cuts !== false && logs.summary.cuts.length > 0;
  colour();
  remember();
  renderLogChannels();
  fetchLogSeries();
}

/** Keep the views: in the preferences, over restarts. */
async function keepViews(kept) {
  try {
    const answer = await post('/api/prefs', { log_views: kept.map(({ name, channels, joined, cuts }) => ({ name, channels, joined, cuts })) });
    if (app.info) app.info.prefs = answer;
  } catch (error) {
    notify(/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
  }
  renderViews();
}

/** The list of views, over the channels: each shows its channels when pressed, a person's own can be deleted, and the
 *  channels shown can be saved as one (a name taken before takes its place). */
function renderViews() {
  const box = $('log-views');
  box.innerHTML = views().map((view, at) => `<div class="view-row"><button type="button" data-view="${at}" class="view-go"><span>${esc(view.name)}</span>` +
    `<small>${view.channels.length === 1 ? t('1 channel') : t('{count} channels', { count: view.channels.length })}</small></button>` +
    (view.mine ? `<button type="button" class="view-drop" data-drop="${esc(view.name)}" aria-label="${esc(t('Delete the view {name}', { name: view.name }))}" ` +
      `data-tip="${esc(t('Delete the view {name}', { name: view.name }))}">×</button>` : '') + '</div>').join('') +
    `<form class="view-save"><input name="name" maxlength="60" spellcheck="false" placeholder="${esc(t('Name of a new view'))}" aria-label="${esc(t('Name of a new view'))}">` +
    `<button type="submit" class="ghost"${logs.summary ? '' : ' disabled'}>${t('Save view')}</button></form>` +
    `<p class="view-note">${t('Saves the channels shown, with the strips they share.')}</p>`;
}

function toggleViews(open = $('log-views').hidden) {
  const box = $('log-views'), button = $('log-views-open');
  if (open && !button) return;
  if (open) {
    hideTip();                                        // the button's tip would lie over the list
    const side = box.parentElement.getBoundingClientRect(), head = button.closest('h3').getBoundingClientRect();
    box.style.top = `${Math.round(head.bottom - side.top + 2)}px`;
    renderViews();
  }
  box.hidden = !open;
  if (button) button.setAttribute('aria-expanded', String(open));
}

/** The channels of the log, to tick: those shown first, whatever is looked for (the cuts and then the channels in the
 *  order of their strips, each tick in its strip's colour), then the rest that the words looked for fit. A channel
 *  ticked goes up among those shown and one let go back to its place: the rows under it stay where they are. Among
 *  those shown, one that can be drawn in another's strip (stripFor) has a button for that, and one drawn in another's
 *  strip sits under that one, with a button to have a strip of its own again. */
export function renderLogChannels() {
  const summary = logs.summary;
  logs.held = null;                                     // (drawn again: a row held under the pointer is in its place)
  if (!summary) { $('log-channels').innerHTML = ''; return; }
  const filter = $('log-search').value.trim().toLowerCase();
  const picked = new Set(logs.picked), known = new Map(summary.channels.map((channel) => [channel.id, channel]));
  const fold = (key, open) => `<button type="button" class="fold" data-fold="${esc(key)}" aria-expanded="${open}" ` +
    `data-tip="${esc(open ? t('Fold them into one row') : t('Show each of them'))}">${open ? '▾' : '▸'}</button>`;
  const unitOf = (channel) => shownAs(channel.unit, summary.display).unit;
  // what a row says of itself: a channel worked out here what it is made of, a recorded one its key and how often
  const tipOf = (channel) => (channel.formula ? `${channel.label} = ${channel.formula}` : channel.computed ? channel.about || channel.label
    : t('{key}, channel {id}, every {ms} ms', { key: channel.key, id: channel.id, ms: channel.every_ms }));
  // a person's own channel is changed with ✎ on its row, the estimate's settings opened with ⚙ on any of its rows
  const settings = t('The settings of the power estimate: fuel, compression ratio, BSFC, best timing and drivetrain loss');
  const edit = (channel) => (channel.computed === 'custom' ? `<button type="button" class="edit" data-edit="${channel.id}" ` +
    `aria-label="${esc(t('Change the channel {name}', { name: channel.label }))}" data-tip="${esc(t('Change the channel {name}', { name: channel.label }))}">✎</button>`
    : ESTIMATE_ROWS.includes(channel.id) ? `<button type="button" class="edit" data-estimate="1" aria-label="${esc(settings)}" data-tip="${esc(settings)}">⚙</button>` : '');
  const row = (channel, { joined = false, member = false, tool = '', folds = null } = {}) => `<label data-id="${channel.id}"${picked.has(channel.id) ? ' data-shown="1"' : ''}${
    joined || member ? ` class="${joined ? 'joined' : 'member'}"` : ''} data-tip="${esc(tipOf(channel))}">
    <input type="checkbox" value="${channel.id}"${picked.has(channel.id) ? ` checked style="accent-color:${lineToken(channel.id)}"` : ''}>
    <span class="name">${esc(channel.label)}${channel.hidden ? TAGS.extra : ''}</span>${folds ? fold(folds, true) : ''}${tool}${edit(channel)}<span class="more">${esc(unitOf(channel))}</span></label>`;
  // a family as one row: ticked, all of it is shown in one strip; ▸ lists each of them under it
  const familyRow = (key, ids, shown) => `<label class="family" data-family="${esc(key)}" data-ids="${ids.join(',')}"${shown ? ` data-id="${ids[0]}" data-shown="1"` : ''}>
    <input type="checkbox" value="family"${shown ? ` checked style="accent-color:${lineToken(ids[0])}"` : ''}>
    <span class="name">${esc(familyLabel(ids.map((id) => known.get(id))))}</span>${fold(key, logs.unfolded.has(key))}<span class="more">${
    t('{count} channels', { count: ids.length })}${unitOf(known.get(ids[0])) ? ` · ${esc(unitOf(known.get(ids[0])))}` : ''}</span></label>`;
  const listed = new Set();
  const list = (channels) => channels.flatMap((channel) => {
    if (listed.has(channel.id)) return [];
    const key = logs.familyOf.get(channel.id), rest = key ? logs.families.get(key).ids.filter((id) => !picked.has(id)) : [];
    if (rest.length < 2) return [row(channel)];
    for (const id of rest) listed.add(id);
    const each = logs.unfolded.has(key) || filter ? channels.filter((other) => rest.includes(other.id)).map((other) => row(other, { member: true })) : [];
    return [familyRow(key, rest, false), ...each];
  });
  const tool = (id, apart) => {
    const into = apart ? null : stripFor(id), said = apart ? t('Draw it in a strip of its own')
      : into && t('Draw it in the strip of {name}, on one scale', { name: (known.get(into[0]) || {}).label });
    return said ? `<button type="button" class="join" data-${apart ? 'apart' : 'join'}="${id}" aria-label="${esc(said)}" data-tip="${esc(said)}">${apart ? '⊖' : '⊕'}</button>` : '';
  };
  const wantedHere = summary.channels.filter((channel) => channel.samples && !picked.has(channel.id) &&
    matches(filter, [channel.label, channel.key, ...(channel.names || [])], channel.hidden ? ['extra'] : []));
  // what the tables of the log's own tune give (computed.py, TableChannel) is listed apart from what is worked out of
  // the log's channels: under a heading of its own, folded until asked for, since a tune has many tables
  const tuned = wantedHere.filter((channel) => channel.computed === 'tune');
  const worked = wantedHere.filter((channel) => channel.computed && channel.computed !== 'tune');
  const measured = wantedHere.filter((channel) => !channel.computed && channel.kind === 'analog');
  const flags = wantedHere.filter((channel) => !channel.computed && channel.kind !== 'analog');
  // the channels worked out here: the settings of the estimate of power (where the log has it) in their heading, and
  // after them a channel of one's own to write
  const estimating = summary.channels.some((channel) => channel.id === ESTIMATED && channel.samples);
  const tools = estimating ? `<span class="list-tools"><button type="button" class="list-tool" data-estimate="1" data-tip="${esc(settings)}">⚙ ${
    t('Estimate')}</button></span>` : '';
  const add = `<button type="button" class="list-add" data-formula="new" data-tip="${esc(t('A channel of your own, worked out by a formula from the log’s channels'))}">＋ ${
    t('New channel from a formula')}</button>`;
  const workedPart = worked.length || !filter
    ? `<h3 class="computed"><span>${t('Computed')} <span class="quiet">${worked.length || ''}</span></span>${tools}</h3>${list(worked).join('')}${filter ? '' : add}` : '';
  const cut = summary.cuts.length;
  const cuts = `<label class="cuts-entry" data-id="${CUTS}"${logs.cutsOn ? ' data-shown="1"' : ''} data-tip="${esc(cut ? t('Everything that cut the engine, in one strip: what cut, how much and for how long')
    : t('Nothing cut the engine during this log'))}"><input type="checkbox" value="${CUTS}" style="accent-color:${CUT_HUES[0]}"${logs.cutsOn ? ' checked' : ''}${cut ? '' : ' disabled'}>
    <span class="name">${t('Cuts')}</span><span class="more">${cut ? (cut === 1 ? t('1 cause') : t('{count} causes', { count: cut })) : t('none')}</span></label>`;
  const shown = [...(logs.cutsOn ? [cuts] : []), ...groups().flatMap((members) => {
    const present = members.filter((id) => known.has(id)), family = present.length > 1 ? wholeFamily(present) : null;
    if (family && !logs.unfolded.has(family.key)) return [familyRow(family.key, present, true)];
    return present.map((id, place) => row(known.get(id), { joined: place > 0, tool: tool(id, place > 0), folds: family && place === 0 ? family.key : null }));
  })];
  const tunedOpen = logs.unfolded.has(TUNED) || Boolean(filter);
  const tunedPart = tuned.length ? `<h3 class="computed"><span data-tip="${esc(t('What the tables of this log’s own tune give at each moment of the log: the tune’s own values, which the ECU does not record'))}">` +
    `${t('From the tune')} <span class="quiet">${tuned.length}</span></span>${filter ? '' : fold(TUNED, tunedOpen)}</h3>${tunedOpen ? list(tuned).join('') : ''}` : '';
  const rest = (!logs.cutsOn && matches(filter, [t('Cuts'), 'cuts'], []) ? cuts : '') + workedPart + tunedPart +
    (measured.length ? `<h3>${t('Measured')} <span class="quiet">${measured.length}</span></h3>${list(measured).join('')}` : '') +
    (flags.length ? `<h3>${t('Switches and states')} <span class="quiet">${flags.length}</span></h3>${list(flags).join('')}` : '');
  // the heading of those shown is there even when none is (a channel is dragged up to it), with the views at its end
  const opener = `<button type="button" id="log-views-open" aria-haspopup="true" aria-expanded="${!$('log-views').hidden}" ` +
    `data-tip="${esc(t('Channels saved to be shown together again'))}">${t('Views')} ▾</button>`;
  $('log-channels').innerHTML = `<h3 class="shown"><span data-tip="${esc(t('Drag a channel to move it, onto another to draw them in one strip, up here to show it, out of here to stop showing it'))}">` +
    `${t('Shown')} <span class="quiet">${shown.length || ''}</span></span>${opener}</h3>${shown.join('')}` +
    (rest || (filter ? `<p class="sub" style="padding:12px 8px">${t('No channel matches.')}</p>` : ''));
}

/** A row ticked or let go of under the pointer keeps its place, its tick in its colour, until the pointer leaves it
 *  (settle): a channel can be shown and hidden again where it is, to see what it does. */
function hold(row, box) {
  const id = box.value === 'family' ? Number(row.dataset.ids.split(',')[0]) : box.value === CUTS ? CUTS : Number(box.value);
  box.style.accentColor = !box.checked ? '' : id === CUTS ? CUT_HUES[0] : lineToken(id);
  if (logs.held === row) return;
  logs.held = row;
  row.addEventListener('mouseleave', (event) => { if (logs.held === row) settle(event.clientX, event.clientY); }, { once: true });
}

/** The list drawn again once the row held was left: the row now under the pointer stays where it is on the screen. */
function settle(x, y) {
  const list = $('log-channels'), under = document.elementFromPoint(x, y);
  const row = under && under.closest('#log-channels label'), key = row && keyOf(row), top = row ? row.getBoundingClientRect().top : 0;
  renderLogChannels();
  const again = key && rowOf(key);
  if (again) list.scrollTop += again.getBoundingClientRect().top - top;
}

/** What a row of the list is, to find it again once the list is drawn anew. */
const keyOf = (row) => (row.dataset.family ? `family ${row.dataset.family}` : `channel ${row.dataset.id}`);
const rowOf = (key) => [...$('log-channels').querySelectorAll('label')].find((row) => keyOf(row) === key) || null;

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
  logs.whole = { from: summary.start_s, to: summary.end_s, series: byId(answer, summary.display) };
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
    if (asked === logs.finer && file === logs.file) { logs.detail = { from: start, to: end, series: byId(answer, summary.display) }; paint(); }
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
  tunePanelRange();                                     // (the engine's path over a table is of the part on show)
}

/** The room the strips have changed, or what they mark (the tuning panel was opened, put away, or had cells chosen). */
export function refitLogs() {
  if (app.view !== 'logs' || !logs.range || $('strips').hidden) return;
  fit();
  paint();
  clearTimeout(logs.timer);
  logs.timer = setTimeout(finer, 70);
}

/** Move the cursor along the log by so many steps of the part on show (a three-hundredth of it each). */
function stepCursor(steps) {
  const summary = logs.summary, step = Math.max(0.01, span() / 300);
  putCursor(Math.max(summary.start_s, Math.min(summary.end_s, logs.cursor + steps * step)));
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

/** Lay out a strip for each channel shown, or for channels drawn together (the cuts first), the time axis and the
 *  strip of the whole log. A strip of several names each in its colour; its range is theirs together, one scale, or
 *  each one's after its name where each line has its own. The ranges are those of the part looked at (sayRange). */
function layout() {
  if (!logs.whole) { logMessage(t('Tick a channel on the left to see it.')); return; }
  const shown = [...(logs.cutsOn ? [[CUTS]] : []), ...groups()].map((ids) => ids.filter((id) => logs.whole.series.has(id))).filter((ids) => ids.length);
  const decimals = new Map(logs.summary.channels.map((channel) => [channel.id, shownAs(channel.unit, logs.summary.display).decimals(channel.decimals)]));
  const scales = shown.map(scaleOf);
  $('strips').innerHTML = shown.map((ids, at) => {
    const id = ids[0], series = logs.whole.series.get(id), scale = scales[at];
    if (id === CUTS) {
      const causes = logs.summary.cuts.map((cut) => `<span class="cause"><i style="background:${hue(cut.cause)}"></i>${esc(cut.name)} ` +
        `<span class="unit">${fmt(cut.seconds, cut.seconds < 1 ? 2 : 1)} s</span>${(cut.why || []).length ? ` · ${esc(cut.why.join(', '))}` : ''}</span>`).join('');
      return `<div class="strip cuts"><div class="head"><span class="label">${t('Cuts')}</span><span class="causes">${causes}</span>` +
        '<span class="now"></span></div><canvas></canvas></div>';
    }
    const many = ids.length > 4 && ids.every((one) => logs.familyOf.get(one) && logs.familyOf.get(one) === logs.familyOf.get(ids[0]));
    const names = ids.length === 1 ? `<span class="label">${esc(series.label)}</span>`
      : many ? `<span class="label">${esc(familyLabel(ids.map(channelOf)))}</span>` : ids.map((one) => {
      const member = logs.whole.series.get(one);
      return `<span class="label member"><i style="background:${lineToken(one)}"></i>${esc(member.label)}${scale.own ? `${member.unit
        ? ` <span class="unit">${esc(member.unit)}</span>` : ''} <span class="span" data-of="${one}"></span>` : ''}</span>`;
    }).join('');
    return `<div class="strip${ids.every((one) => logs.whole.series.get(one).kind !== 'analog') ? ' flag' : ''}${ids.length > 1 ? ' together' : ''}"><div class="head">
    ${names}${scale.own ? '' : `<span class="unit">${esc(series.unit)}</span><span class="span"></span>`}
    <span class="now"></span></div><canvas></canvas></div>`;
  }).join('') + `<div class="time-axis"><canvas class="ticks"></canvas><canvas class="overview" aria-label="${esc(t('The whole log, with the part shown above marked'))}"></canvas></div>`;
  const nodes = [...$('strips').querySelectorAll('.strip')];
  logs.strips = shown.map((ids, i) => ({ id: ids[0], ids, decimals: new Map(ids.map((id) => [id, decimals.get(id) || 0])), node: nodes[i],
    canvas: nodes[i].querySelector('canvas'), now: nodes[i].querySelector('.now'),
    spans: [...nodes[i].querySelectorAll('.span')].map((span) => [span.dataset.of ? Number(span.dataset.of) : null, span]),
    low: ids[0] === CUTS || ids.every((one) => logs.whole.series.get(one).kind !== 'analog'), ...scales[i] }));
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

/** A strip's scale, over the whole log: from the lowest reading of its channels to the highest ("samples": whether
 *  there are any); and how it shows nought. A channel alone that rests there (RESTS of its readings, or more) and
 *  leaves it at times is acting where it is off nought, as a correction does: its nought line is drawn and the
 *  stretches off it are filled ("fill"). One, or several together, going either side of nought has the line ("line").
 *  What the part looked at is drawn on is worked out from this as it is drawn (seenScale). */
function scaleOf(ids) {
  const all = ids[0] === CUTS ? [] : ids.map((id) => logs.whole.series.get(id)).filter((series) => series && series.samples && series.values.length);
  if (!all.length) return { samples: 0, min: 0, max: 0, line: false, fill: false, own: null };
  const min = Math.min(...all.map((series) => series.min)), max = Math.max(...all.map((series) => series.max));
  const scale = { samples: all.reduce((sum, series) => sum + series.samples, 0), min, max, line: false, fill: false, own: null };
  // channels of several units drawn together: each line on a scale of its own, from its lowest to its highest
  if (new Set(all.map((series) => series.unit)).size > 1) {
    scale.own = new Map(all.map((series) => [series.id, { min: series.min, max: series.max }]));
    return scale;
  }
  if (!(min < max)) return scale;
  if (all.length === 1) {
    let at = 0;
    for (const value of all[0].values) if (value === 0) at += 1;
    scale.fill = at / all[0].values.length >= RESTS;
  }
  scale.line = scale.fill || (min < 0 && max > 0);
  return scale;
}

/** The lowest and the highest reading of a channel in the part looked at, each where it was first: {low, lowAt, high,
 *  highAt}, or null where it has none. Looked at closer than it is recorded, with no reading inside, those on either
 *  side. The readings fetched keep the lowest and the highest of each stretch they thin (logfile.py): these are the
 *  log's own. */
function extremes(series, from, to) {
  if (!series || !series.samples || !series.values.length) return null;
  const [first, last] = within(series.seconds, from, to);
  let low = -1, high = -1;
  for (const inside of [true, false]) {
    for (let i = first; i <= last; i += 1) {
      const value = series.values[i];
      if (value == null || (inside && (series.seconds[i] < from || series.seconds[i] > to))) continue;
      if (low < 0 || value < series.values[low]) low = i;
      if (high < 0 || value > series.values[high]) high = i;
    }
    if (low >= 0) break;
  }
  return low < 0 ? null : { low: series.values[low], lowAt: series.seconds[low], high: series.values[high], highAt: series.seconds[high] };
}

/** A scale from ``low`` to ``high`` no narrower than STEPS of the last decimal shown: a reading that hardly moves is
 *  not blown up into a zigzag over the whole strip. It is widened about its middle, as far as ``whole`` (what the
 *  whole log reaches) allows, so that a channel resting at its lowest lies low; one that never moves more is drawn
 *  on that. */
function widen(low, high, whole, decimals) {
  const least = STEPS * 10 ** -decimals;
  if (high - low >= least) return [low, high];
  if (whole.max - whole.min <= least) return [whole.min, whole.max];
  const start = Math.max(whole.min, Math.min(whole.max - least, (low + high - least) / 2));
  return [start, start + least];
}

/** What the part looked at is drawn on in a strip: from the lowest reading of its channels there to the highest
 *  (widen), nought kept in sight for one resting at nought; a switch or a state over the whole log, since where it
 *  lies says what it is. {seen: id -> its extremes there, min, max} for one scale; {seen, own: id -> {min, max}}
 *  where each line has its own. */
function seenScale(strip, from, to) {
  const seen = new Map();
  for (const id of strip.ids) {
    const found = extremes(source(id), from, to);
    if (found) seen.set(id, found);
  }
  const drawnOn = (ids) => {
    let low = Infinity, high = -Infinity, least = Infinity, most = -Infinity, decimals = 0;
    for (const id of ids) {
      const all = logs.whole.series.get(id), found = seen.get(id);
      if (!all || !all.samples || !(all.kind !== 'analog' || found)) continue;
      low = Math.min(low, all.kind === 'analog' ? found.low : all.min);
      high = Math.max(high, all.kind === 'analog' ? found.high : all.max);
      least = Math.min(least, all.min);
      most = Math.max(most, all.max);
      decimals = Math.max(decimals, strip.decimals.get(id) || 0);
    }
    if (!(low <= high)) return { min: 0, max: 0 };
    if (strip.fill) { low = Math.min(low, 0); high = Math.max(high, 0); }
    const [min, max] = widen(low, high, { min: Math.min(least, low), max: Math.max(most, high) }, decimals);
    return { min, max };
  };
  if (strip.own) return { seen, own: new Map(strip.ids.map((id) => [id, drawnOn([id])])) };
  return { seen, ...drawnOn(strip.ids) };
}

/** A strip's lowest and highest reading in the part looked at, said in its head; a press on one puts the cursor where
 *  it was, the pointer resting on one shows where first. Several channels on one scale: the strip's lowest and highest,
 *  each in the colour of the channel that read it; lines each on its own: each one's after its name. */
function sayRange(strip, seen) {
  const mark = (id, value, moment, highest) => {
    const when = { when: `${fmt(moment, 2)} s` };
    const tip = highest ? t('Highest in the part shown, at {when}: put the cursor there', when) : t('Lowest in the part shown, at {when}: put the cursor there', when);
    return `<button type="button" class="extreme" data-at="${moment}"${strip.ids.length > 1 && !strip.own ? ` style="color:${lineToken(id)}"` : ''} ` +
      `data-tip="${esc(tip)}">${fmt(value, strip.decimals.get(id) || 0)}</button>`;
  };
  for (const [of, span] of strip.spans) {
    let lowest = null, highest = null;
    for (const [id, found] of seen) {
      if (of != null && id !== of) continue;
      if (!lowest || found.low < lowest[1].low) lowest = [id, found];
      if (!highest || found.high > highest[1].high) highest = [id, found];
    }
    const said = lowest ? t('{low} to {high}', { low: mark(lowest[0], lowest[1].low, lowest[1].lowAt, false),
      high: mark(highest[0], highest[1].high, highest[1].highAt, true) }) : esc(t('nothing recorded here'));
    if (span.said !== said) { span.said = said; span.innerHTML = said; }
  }
}

/** Share the height the view has among the strips (see TALLEST), so that every one of them is in sight and nothing
 *  here scrolls up or down. Whether the strips are tight is kept for the drawing. */
function fit() {
  const box = $('strips'), stage = box.closest('.stage');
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
    strip.node.classList.toggle('over', strip.id !== CUTS || (logs.tight && strip.high < OVER));
  }
}

/** Where what a strip draws begins: a channel's line at the top of its strip, under its name; the cuts under the room
 *  their names have, or at the top where those lie over the bands. */
const headOf = (strip) => (strip.id !== CUTS ? 0 : !logs.tight ? HEAD : strip.high < OVER ? 0 : HEAD_TIGHT);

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
  ctx.font = `11px ${FONT}`;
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
  // the moment whose readings are said: the pointer's on a strip, else the cursor's, where either is in sight
  const pointing = logs.hover != null && !logs.drag, sight = (moment) => (moment != null && moment >= from && moment <= to ? moment : null);
  const at = sight(pointing ? logs.hover : logs.cursor), cursor = sight(logs.cursor);
  // the stretches in which the engine was in a cell chosen on the tuning panel's table (tune-panel.js)
  const chosen = panelBands().filter(([start, end]) => end >= from && start <= to);
  for (const strip of logs.strips) {
    const { ctx, width: wide, height } = sized(strip.canvas);
    const x = (moment) => (moment - from) / (to - from) * wide;
    const top = headOf(strip);                          // where a name has its own room, what is drawn begins under it
    if (chosen.length) {
      ctx.save();
      ctx.globalAlpha = 0.26;
      ctx.fillStyle = colours.now;
      for (const [start, end] of chosen) ctx.fillRect(x(start), top, Math.max(2, x(end) - x(start)), height - top);
      ctx.restore();
    }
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
      if (at != null) {
        const found = cuts && cutAt(cuts, at);
        if (found) strip.now.textContent = `${t('{name} {percent} %', { name: label(found[0]), percent: fmt(found[1], 0) })}${found[2] ? ` · ${found[2]}` : ''}`;
      }
    } else {
      if (cuts) bands(ctx, cuts.runs, x, wide, top, height, false);
      // one scale for the strip, whichever of its channels are drawn in it, over the part looked at (seenScale)
      const scale = seenScale(strip, from, to);
      sayRange(strip, scale.seen);
      const flat = !(scale.max > scale.min), low = height - 4, room = Math.max(1, low - top - 3);
      const stripY = (value) => (flat ? low - room / 2 : low - room * (value - scale.min) / (scale.max - scale.min)), y = stripY;
      if (strip.line && !flat && scale.min <= 0 && scale.max >= 0) {
        // nought, dashed across the strip: what a correction rests at, and acts away from
        const base = Math.round(y(0)) + 0.5;
        ctx.save();
        ctx.strokeStyle = colours.axis;
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(0, base);
        ctx.lineTo(wide, base);
        ctx.stroke();
        ctx.restore();
      }
      const said = [];
      for (const id of strip.ids) {
        const series = source(id), mine = lineColour(id);
        if (!series || !series.samples || !series.values.length) continue;
        const own = scale.own && scale.own.get(id), level = !own ? null : !(own.max > own.min) ? () => low - room / 2
          : (value) => low - room * (value - own.min) / (own.max - own.min);
        const y = level || stripY;
        const steps = series.kind !== 'analog';
        const [first, last] = within(series.seconds, from, to);
        // a line for each run of readings: a channel worked out here has none where it says nothing (null), a gap
        const line = new Path2D(), runs = [];
        for (let i = first; i <= last; i += 1) {
          const value = series.values[i], run = runs[runs.length - 1];
          if (value == null) { if (run) run.open = false; continue; }
          if (!run || !run.open) { line.moveTo(x(series.seconds[i]), y(value)); runs.push({ from: i, to: i, open: true }); continue; }
          if (steps) line.lineTo(x(series.seconds[i]), y(series.values[i - 1]));       // a switch holds its state until it changes
          line.lineTo(x(series.seconds[i]), y(value));
          run.to = i;
        }
        if (strip.fill && !flat) {
          // a channel resting at nought: what lies off it filled faintly in its colour, so that each stretch it acts
          // in stands out however low the strip is
          const area = new Path2D();
          for (const run of runs) {
            area.moveTo(x(series.seconds[run.from]), y(0));
            for (let i = run.from; i <= run.to; i += 1) {
              if (steps && i > run.from) area.lineTo(x(series.seconds[i]), y(series.values[i - 1]));
              area.lineTo(x(series.seconds[i]), y(series.values[i]));
            }
            area.lineTo(x(series.seconds[run.to]), y(0));
            area.closePath();
          }
          ctx.save();
          ctx.globalAlpha = 0.24;
          ctx.fillStyle = mine;
          ctx.fill(area);
          ctx.restore();
        }
        ctx.strokeStyle = mine;
        ctx.lineWidth = height < 40 || strip.ids.length > 2 ? 1.5 : 2;
        ctx.lineJoin = ctx.lineCap = 'round';
        ctx.stroke(line);
        if (at != null) {
          const index = nearest(series.seconds, at), value = series.values[index];
          if (value == null) { said.push([id, '–', series.unit, null]); continue; }          // nothing to say there
          ctx.beginPath();
          ctx.arc(x(series.seconds[index]), y(value), height < 40 ? 3 : 4, 0, Math.PI * 2);
          ctx.fillStyle = mine;
          ctx.fill();
          ctx.strokeStyle = colours.surface;
          ctx.lineWidth = 2;
          ctx.stroke();
          said.push([id, fmt(value, strip.decimals.get(id)), series.unit, value]);
        }
      }
      // the value of each of its channels there; several each in its colour, the unit said once
      if (said.length === 1) strip.now.textContent = withUnit(said[0][1], said[0][2]);
      else if (said.length > 4 && !strip.own && said.some((one) => one[3] != null)) {
        // many of one kind (each cylinder's): how far apart they are, the lowest and the highest, each in its colour
        const order = said.filter((one) => one[3] != null).sort((a, b) => a[3] - b[3]), [low, high] = [order[0], order[order.length - 1]];
        strip.now.innerHTML = `<b style="color:${lineToken(low[0])}">${esc(low[1])}</b> … <b style="color:${lineToken(high[0])}">${esc(high[1])}</b>` +
          `${low[2] ? ` <span class="unit">${esc(low[2])}</span>` : ''}`;
      }
      else if (said.length && strip.own) {
        strip.now.innerHTML = said.map(([id, value, unit]) => `<b style="color:${lineToken(id)}">${esc(withUnit(value, unit))}</b>`).join(' · ');
      } else if (said.length) {
        strip.now.innerHTML = `${said.map(([id, value]) => `<b style="color:${lineToken(id)}">${esc(value)}</b>`).join(' · ')}` +
          `${said[0][2] ? ` <span class="unit">${esc(said[0][2])}</span>` : ''}`;
      }
    }
    if (logs.drag && logs.drag.how === 'pick') {
      const a = x(Math.min(logs.drag.from, logs.drag.to)), b = x(Math.max(logs.drag.from, logs.drag.to));
      ctx.fillStyle = colours.wash;
      ctx.fillRect(a, top, b - a, height - top);
    }
    if (cursor != null) {
      // the cursor where it was put: marked more than the pointer's line, which goes on beside it; more still with the
      // pointer on it, where a press takes it away
      ctx.save();
      ctx.globalAlpha = logs.near ? 0.9 : 0.55;
      ctx.strokeStyle = colours.ink;
      ctx.lineWidth = logs.near ? 1.5 : 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(x(cursor)) + 0.5, top);
      ctx.lineTo(Math.round(x(cursor)) + 0.5, height);
      ctx.stroke();
      ctx.restore();
    }
    if (pointing) {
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
  ctx.font = `11px ${FONT}`;
  ctx.textBaseline = 'middle';
  // the moment under the pointer (or the cursor's) is said here, once for all the strips; a mark of the axis it would
  // lie on gives way
  const pointed = at != null ? `${fmt(at, 2)} s` : '';
  const long = pointed ? ctx.measureText(pointed).width + 12 : 0;
  const left = Math.max(0, Math.min(wide - long, (at - from) / (to - from) * wide - long / 2));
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
  paintTunePanel(at);                                   // the tune beside the log: its ring goes where the moment is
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
  if (logs.cursor != null) {
    // where the cursor is in the whole log, in sight above or not
    ctx.globalAlpha = 0.55;
    ctx.strokeStyle = colours.ink;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(Math.round(x(logs.cursor)) + 0.5, 0);
    ctx.lineTo(Math.round(x(logs.cursor)) + 0.5, height);
    ctx.stroke();
  }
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

/** Put the cursor at a moment (null: take it away), bringing the moment into sight where it is not. */
function putCursor(moment) {
  logs.cursor = moment;
  if (moment == null) feel(null);                       // (nothing left to take away under the pointer)
  if (moment != null && (moment < logs.range[0] || moment > logs.range[1])) look(moment - span() / 2, span()); else paint();
}

/** The cursor's moment where it is in sight, else undefined: what zooming keeps in its place before the pointer. */
const cursorShown = () => (logs.cursor != null && logs.cursor >= logs.range[0] && logs.cursor <= logs.range[1] ? logs.cursor : undefined);

/** Whether a place across the strips (clientX) is on the cursor's line, near enough for a press to take it away. */
function onCursor(clientX) {
  const shown = cursorShown(), first = logs.strips[0];
  if (shown === undefined || !first) return false;
  const box = first.canvas.getBoundingClientRect();
  return Math.abs(box.left + (shown - logs.range[0]) / span() * box.width - clientX) <= NEAR;
}

/** The pointer on the cursor's line (``clientX``; null: off the strips): the line stands out and the pointer becomes a
 *  hand, since a press there takes the cursor away. */
function feel(clientX) {
  const near = clientX != null && onCursor(clientX);
  if (near === logs.near) return;
  logs.near = near;
  $('strips').classList.toggle('on-cursor', near);
  paint();
}

// ---- the mouse, the wheel and the keys ---------------------------------------------------------------------------

/** Where a press on the strip of the whole falls, and at which moment. */
function onOverview(event) {
  const box = logs.overview.getBoundingClientRect(), summary = logs.summary, length = summary.end_s - summary.start_s;
  const px = event.clientX - box.left, x = (moment) => (moment - summary.start_s) / length * box.width;
  return { box, at: summary.start_s + px / box.width * length, how: grip(px, x(logs.range[0]), x(logs.range[1])) };
}

// ---- dragging channels in the list ---------------------------------------------------------------------------------
// A row is dragged: dropped in the middle of a shown channel's row, the channel is drawn in that channel's strip;
// between rows of those shown it goes there (in a strip of its own, or in the strip of the rows on either side where
// they share one), ticked if it was not; out of those shown it is no longer shown. Nothing in the list moves while it
// is dragged: a line says where it would go, a ring which strip it would be drawn in. Joining takes the middle of a
// row (INTO) and is kept while the pointer stays well inside it (STAY), so that it does not flicker into moving.

const DRAG_FROM = 4;                                  // px a press moves before it is a drag
const INTO = [0.3, 0.7], STAY = [0.18, 0.82];          // shares of a row's height: where joining begins, and holds
const EDGE = 32;                                      // px from the list's top or bottom where it scrolls by itself
const dragging = { id: null, ids: [], label: '', row: null, x: 0, y: 0, moved: false, ghost: null, target: null, frame: 0, ended: 0 };

/** The rows of the channels shown (not the cuts), in the order of their strips. */
const shownRows = () => [...$('log-channels').querySelectorAll('label[data-shown]')].filter((row) => row.dataset.id !== CUTS);

/** Where a drop at (x, y) would put the channel dragged: {how: 'into', row} (that channel's strip), {how: 'at',
 *  index} (before the index-th shown row; their number: after all), {how: 'hide'}, or null (nothing). */
function dropAt(x, y) {
  const list = $('log-channels'), box = list.getBoundingClientRect();
  if (x < box.left - 24 || x > box.right + 24 || y < box.top - EDGE || y > box.bottom + EDGE) return null;
  const rows = shownRows(), shown = logs.picked.includes(dragging.id);
  const under = document.elementFromPoint(Math.min(Math.max(x, box.left + 1), box.right - 1), Math.min(Math.max(y, box.top + 1), box.bottom - 1));
  const row = under && under.closest('#log-channels label[data-id]');
  if (row && row.dataset.shown && row.dataset.id !== CUTS) {
    const r = row.getBoundingClientRect(), share = (y - r.top) / r.height, index = rows.indexOf(row);
    const [a, b] = dragging.target && dragging.target.how === 'into' && dragging.target.row === row ? STAY : INTO;
    if (!dragging.ids.includes(Number(row.dataset.id)) && share >= a && share <= b) return { how: 'into', row };
    return { how: 'at', index: share < 0.5 ? index : index + 1 };
  }
  const last = rows[rows.length - 1], heading = list.querySelector('h3.shown');
  const end = last ? last.getBoundingClientRect().bottom : heading ? heading.getBoundingClientRect().bottom : box.top;
  if (y <= end + 6 || (row && row.dataset.id === CUTS)) return { how: 'at', index: y < (rows[0] ? rows[0].getBoundingClientRect().top : end) ? 0 : rows.length };
  return shown ? { how: 'hide' } : null;
}

/** The drop at an index, as place() takes it: before that row, in its strip where the rows on either side share one. */
function dropPlace(index) {
  const rows = shownRows().map((row) => Number(row.dataset.id)), all = groups();
  const strip = (id) => all.findIndex((members) => members.includes(id));
  const before = index < rows.length ? rows[index] : null;
  return { before, inside: before != null && index > 0 && strip(rows[index - 1]) === strip(before) };
}

/** Whether a drop would change anything: not the channel onto itself, nor to where it is already. */
function dropChanges(target) {
  if (!target) return false;
  if (target.how !== 'at') return true;
  if (!logs.picked.includes(dragging.id)) return true;
  const rows = shownRows().map((row) => Number(row.dataset.id)), at = rows.indexOf(dragging.id), { inside } = dropPlace(target.index);
  return !((target.index === at || target.index === at + 1) && inside === logs.joined.has(dragging.id));
}

/** What the drag would do, said: on the row ringed, or the line where it would go, and in words beside the pointer. */
function paintDrag() {
  const list = $('log-channels'), target = dropChanges(dragging.target) ? dragging.target : null;
  for (const row of list.querySelectorAll('.drop-into')) if (!target || target.row !== row) row.classList.remove('drop-into');
  let line = $('drop-line');
  if (!line) { line = document.createElement('div'); line.id = 'drop-line'; line.className = 'drop-line'; }
  if (line.parentElement !== list) list.append(line);
  line.hidden = !(target && target.how === 'at');
  if (target && target.how === 'into') target.row.classList.add('drop-into');
  if (target && target.how === 'at') {
    const rows = shownRows(), { inside } = dropPlace(target.index), next = rows[target.index], previous = rows[target.index - 1];
    line.style.top = `${next ? next.offsetTop - 1 : previous ? previous.offsetTop + previous.offsetHeight - 1 : 0}px`;
    line.classList.toggle('inside', inside);
  }
  const into = target && target.how === 'into' ? target.row.querySelector('.name').textContent : null;
  const said = !target ? '' : into ? t('Draw it with {name}', { name: into }) : target.how === 'hide' ? t('Stop showing it')
    : logs.picked.includes(dragging.id) ? t('Move it here') : t('Show it here');
  dragging.ghost.innerHTML = `<b>${esc(dragging.label)}</b>${said ? `<span>${esc(said)}</span>` : ''}`;
  dragging.ghost.style.left = `${dragging.x + 14}px`;
  dragging.ghost.style.top = `${dragging.y + 10}px`;
}

/** Near the list's top or bottom it scrolls by itself, so that a channel far down can be dragged up among those shown. */
function scrollWhileDragging() {
  dragging.frame = 0;
  if (!dragging.moved) return;
  const list = $('log-channels'), box = list.getBoundingClientRect();
  const by = dragging.y < box.top + EDGE ? -Math.ceil((box.top + EDGE - dragging.y) / 4) : dragging.y > box.bottom - EDGE ? Math.ceil((dragging.y - box.bottom + EDGE) / 4) : 0;
  if (by && dragging.x > box.left - 24 && dragging.x < box.right + 24) {
    const before = list.scrollTop;
    list.scrollTop += Math.max(-14, Math.min(14, by));
    if (list.scrollTop !== before) { dragging.target = dropAt(dragging.x, dragging.y); paintDrag(); }
  }
  dragging.frame = requestAnimationFrame(scrollWhileDragging);
}

/** The drag ends: dropped (``drop``), it does what its line or ring said; let go of with Escape, nothing. */
function endDrag(drop) {
  const { ids, target, moved } = dragging;
  // what it does is read off the list as it is, before anything of the drag is put away
  const does = drop && moved && dropChanges(target) ? (target.how === 'at' ? { ...target, place: dropPlace(target.index) } : target) : null;
  cancelAnimationFrame(dragging.frame);
  if (dragging.ghost) dragging.ghost.remove();
  if (dragging.row) dragging.row.classList.remove('dragged');
  for (const row of $('log-channels').querySelectorAll('.drop-into')) row.classList.remove('drop-into');
  if ($('drop-line')) $('drop-line').hidden = true;
  document.body.classList.remove('dragging-channel');
  Object.assign(dragging, { id: null, ids: [], label: '', row: null, moved: false, ghost: null, target: null, frame: 0,
    ended: moved ? performance.now() : dragging.ended });
  if (!does) return;
  // a channel, or a family dragged as one: all of it goes where it is dropped, in one strip
  const ticking = ids.some((id) => !logs.picked.includes(id));
  if (does.how === 'hide') hideAll(ids);
  else if (does.how === 'into') for (const id of ids) place(id, { into: Number(does.row.dataset.id) });
  else {
    place(ids[0], does.place);
    for (const id of ids.slice(1)) place(id, { into: ids[0] });
  }
  remember();
  renderLogChannels();
  if (ticking || does.how === 'hide') fetchLogSeries(); else if (logs.whole) layout();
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
  $('log-tabs').addEventListener('click', (event) => {
    const tab = event.target.closest('button[data-tab]');
    if (!tab || tab.getAttribute('aria-disabled') === 'true') return;
    logs.tab = tab.dataset.tab;
    store.set('fttune-log-tab', logs.tab);
    paintLogTabs();
  });
  paintLogTabs();
  // renaming the log on show: its pencil, a double-click on its name, or F2
  $('log-rename').dataset.tip = t('Rename (F2)');
  $('log-rename').addEventListener('click', startRename);
  $('log-title').addEventListener('dblclick', startRename);
  // the views: the list opens over the channels (nothing moves), and goes with a press elsewhere, Escape, or when
  // the channels are scrolled
  $('log-channels').addEventListener('click', (event) => {
    if (event.target.closest('#log-views-open')) { toggleViews(); return; }
    const folding = event.target.closest('button[data-fold]');
    if (!folding) return;
    event.preventDefault();                            // (not a press on the row's tick)
    if (!logs.unfolded.delete(folding.dataset.fold)) logs.unfolded.add(folding.dataset.fold);
    renderLogChannels();
  });
  $('log-channels').addEventListener('scroll', () => { if (!$('log-views').hidden) toggleViews(false); });
  window.addEventListener('resize', () => { if (!$('log-views').hidden) toggleViews(false); });
  $('log-views').addEventListener('click', (event) => {
    const go = event.target.closest('button[data-view]'), drop = event.target.closest('button[data-drop]');
    if (go) { showView(views()[Number(go.dataset.view)]); toggleViews(false); }
    else if (drop) keepViews((prefs().log_views || []).filter((view) => view.name !== drop.dataset.drop));
  });
  $('log-views').addEventListener('submit', (event) => {
    event.preventDefault();
    const name = event.target.elements.name.value.trim().replace(/\s+/g, ' ');
    if (!name || !logs.summary) return;
    keepViews([...(prefs().log_views || []).filter((view) => view.name.toLowerCase() !== name.toLowerCase()), { name, ...viewNow() }]);
  });
  document.addEventListener('mousedown', (event) => {
    if (!$('log-views').hidden && !event.target.closest('#log-views, #log-views-open')) toggleViews(false);
  });
  $('log-search').addEventListener('input', renderLogChannels);
  window.addEventListener('fttune-units', () => { if (logs.summary) { renderLogChannels(); fetchLogSeries(); } });
  $('log-channels').addEventListener('change', (event) => {
    const box = event.target, row = box.closest('label');
    if (box.value === CUTS) logs.cutsOn = box.checked;
    else if (box.value === 'family') {
      const ids = row.dataset.ids.split(',').map(Number);
      if (box.checked) showAll(ids); else hideAll(ids);
    } else {
      const id = Number(box.value);
      if (box.checked && logs.familyOf.has(id)) showAll([id]);       // into the strip its family is in, if one is
      else {
        if (!box.checked) release(id);
        logs.picked = box.checked ? [...logs.picked, id] : logs.picked.filter((other) => other !== id);
        colour();
      }
    }
    remember();
    fetchLogSeries();
    // what is shown goes to the top of the list, in its colour: once the pointer has left its row, so that it can be
    // ticked and let go of again where it is; from the keyboard at once
    if (row && row.matches(':hover')) hold(row, box); else renderLogChannels();
  });
  // a row pressed and moved is dragged (see dropAt); a press that does not move ticks it, as a press does
  $('log-channels').addEventListener('mousedown', (event) => {
    const row = event.target.closest('label[data-id], label[data-family]');
    if (event.button !== 0 || !row || row.dataset.id === CUTS || event.target.closest('button') || !logs.summary) return;
    const ids = row.dataset.ids ? row.dataset.ids.split(',').map(Number) : [Number(row.dataset.id)];
    Object.assign(dragging, { id: ids[0], ids, label: row.querySelector('.name').textContent, row, key: keyOf(row), x: event.clientX,
      y: event.clientY, moved: false, target: null });
  });
  window.addEventListener('mousemove', (event) => {
    if (dragging.id == null) return;
    if (!dragging.moved) {
      if (Math.hypot(event.clientX - dragging.x, event.clientY - dragging.y) < DRAG_FROM) return;
      dragging.moved = true;
      if (logs.held) { renderLogChannels(); dragging.row = rowOf(dragging.key) || dragging.row; }   // a row just ticked goes to its place first
      dragging.ghost = document.createElement('div');
      dragging.ghost.className = 'drag-ghost';
      document.body.append(dragging.ghost);
      dragging.row.classList.add('dragged');
      document.body.classList.add('dragging-channel');
      dragging.frame = requestAnimationFrame(scrollWhileDragging);
    }
    Object.assign(dragging, { x: event.clientX, y: event.clientY });
    dragging.target = dropAt(event.clientX, event.clientY);
    paintDrag();
  });
  window.addEventListener('mouseup', () => { if (dragging.id != null) endDrag(true); });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && dragging.moved) { event.preventDefault(); endDrag(false); } }, true);
  $('log-channels').addEventListener('click', (event) => {            // the release of a drag ticks nothing
    if (performance.now() - dragging.ended < 300) { event.preventDefault(); event.stopPropagation(); }
  }, true);
  // a channel drawn in the strip above it, or in one of its own again: the readings are there already
  $('log-channels').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-join], button[data-apart]');
    if (!button) return;
    event.preventDefault();                            // (a press on it is not one on the row's tick)
    join(Number(button.dataset.join || button.dataset.apart), Boolean(button.dataset.apart));
    remember();
    renderLogChannels();
    if (logs.whole) layout();
  });
  const strips = $('strips');
  const watched = new ResizeObserver(() => { if (app.view === 'logs' && logs.range && !strips.hidden) { fit(); paint(); } });
  watched.observe(strips.closest('.stage'));
  watched.observe(strips.closest('.stage').querySelector('.stage-head'));
  watched.observe(strips.parentElement);                // (beside the tuning panel, the strips have less room)
  strips.addEventListener('mousedown', (event) => {
    if (!logs.range || event.button !== 0) return;
    if (event.target === logs.overview) {
      const found = onOverview(event);
      if (found.how === 'jump') look(found.at - span() / 2, span());        // a press beside the part shown brings it there
      logs.drag = { how: found.how === 'jump' ? 'slide' : found.how, box: found.box, grip: found.how === 'jump' ? span() / 2 : found.at - logs.range[0],
        range: [...logs.range] };
    } else if (event.target.closest('.strip canvas')) {
      const moment = momentAt(event);
      logs.drag = event.shiftKey ? { how: 'pick', from: moment, to: moment }
        : { how: 'move', x: event.clientX, at: moment, moved: false, box: logs.strips[0].canvas.getBoundingClientRect(), range: [...logs.range] };
    } else return;
    logs.hover = null;
    document.body.classList.add('grabbing');
    event.preventDefault();
  });
  strips.addEventListener('mousemove', (event) => {
    if (logs.drag || !logs.range) return;
    if (event.target === logs.overview) { logs.overview.style.cursor = gripCursor(onOverview(event).how); return; }
    // the pointer on a strip's lowest or highest reading shows where it was, before a press puts the cursor there
    const before = logs.hover, mark = event.target.closest('.extreme'), onStrip = !mark && event.target.closest('.strip canvas');
    logs.hover = mark ? Number(mark.dataset.at) : onStrip ? momentAt(event) : null;
    feel(onStrip ? event.clientX : null);
    if (before !== logs.hover) paint();
  });
  strips.addEventListener('mouseleave', () => { if (!logs.drag) { logs.hover = null; feel(null); paint(); } });
  strips.addEventListener('click', (event) => {
    const mark = event.target.closest('.extreme');
    if (mark) putCursor(Number(mark.dataset.at));
  });
  // the wheel zooms around the cursor while it is in sight (it stays where it is), else around the pointer (or the
  // lowest or highest reading it rests on); over the strip of the whole, around the middle of the part shown
  strips.addEventListener('wheel', (event) => {
    if (!logs.range || !(event.target === logs.overview || event.target.closest('.strip'))) return;
    event.preventDefault();
    const says = wheelSays(event), summary = logs.summary;
    if (event.target === logs.overview) {
      if (says.sideways != null) look(logs.range[0] + says.sideways / width() * (summary.end_s - summary.start_s), span()); else zoom(says.times, cursorShown());
    } else if (says.sideways != null) move(says.sideways / width());
    else zoom(says.times, cursorShown() ?? logs.hover ?? momentAt(event));
  }, { passive: false });
  strips.addEventListener('dblclick', (event) => { if (logs.range && event.target.closest('.strip canvas')) zoom(event.shiftKey ? 2.5 : 0.4, momentAt(event)); });
  window.addEventListener('mousemove', (event) => {
    const drag = logs.drag;
    if (!drag) return;
    if (drag.how === 'move') {
      if (!drag.moved && Math.abs(event.clientX - drag.x) < DRAG_FROM) return;       // not yet: a press that stays puts the cursor
      drag.moved = true;
      look(drag.range[0] - (event.clientX - drag.x) / drag.box.width * (drag.range[1] - drag.range[0]), drag.range[1] - drag.range[0]);
    } else if (drag.how === 'pick') { drag.to = momentAt(event); paint(); } else {
      const summary = logs.summary, at = summary.start_s + (event.clientX - drag.box.left) / drag.box.width * (summary.end_s - summary.start_s);
      const [start, end] = drag.range;
      if (drag.how === 'slide') look(at - drag.grip, end - start);
      else if (drag.how === 'from') look(Math.min(at, end), end - Math.min(at, end));
      else look(start, at - start);
    }
  });
  window.addEventListener('mouseup', (event) => {
    const drag = logs.drag;
    if (!drag) return;
    logs.drag = null;
    document.body.classList.remove('grabbing');
    if (drag.how === 'pick' && Math.abs(drag.to - drag.from) > span() * 0.01) look(Math.min(drag.from, drag.to), Math.abs(drag.to - drag.from));
    else if (drag.how === 'move' && !drag.moved) {
      // a press that did not move the strips puts the cursor there, or takes it away where it was on it (the second
      // press of a double-click, which zooms there, puts it there again)
      const away = event.detail < 2 && onCursor(drag.x);
      logs.hover = drag.at;                              // (the pointer is still there)
      putCursor(away ? null : drag.at);
      feel(drag.x);
    } else paint();
  });
  document.addEventListener('keydown', (event) => {
    if (app.view !== 'logs' || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === 'Escape' && loading()) { event.preventDefault(); if ($('log-loading').cancel) $('log-loading').cancel(); return; }
    if (event.key === 'Escape' && !$('log-views').hidden) { toggleViews(false); return; }
    if (event.key === 'F2' && logs.file && !loading() && !(event.target instanceof Element && event.target.closest('input, select, textarea'))) {
      event.preventDefault();
      startRename();
      return;
    }
    const where = event.target instanceof Element ? event.target : null;
    if (!logs.range || loading() || (where && where.closest('input, select, textarea, [contenteditable]')) || !$('sheet').hidden) return;
    // the keys zoom around the cursor where it is in sight, else the pointer, else the middle; Escape closes what lies
    // over the page first (each closes itself), and takes the cursor away only where nothing does
    const around = cursorShown() ?? logs.hover ?? undefined, over = ['spot', 'send', 'agent-panel', 'notice', 'menu-list'].some((id) => $(id) && !$(id).hidden);
    if (!over && tunePanelKey(event)) { event.preventDefault(); return; }       // the tuning panel's own keys (tune-panel.js)
    // with the cursor in sight the arrows move it (Shift: ten times as far), and what it says goes with it; else they
    // move the part on show
    const stepped = cursorShown() !== undefined;
    const does = {
      ArrowLeft: () => (stepped ? stepCursor(event.shiftKey ? -10 : -1) : move(event.shiftKey ? -1 : -0.2)),
      ArrowRight: () => (stepped ? stepCursor(event.shiftKey ? 10 : 1) : move(event.shiftKey ? 1 : 0.2)),
      '+': () => zoom(0.5, around), '=': () => zoom(0.5, around), '-': () => zoom(2, around), _: () => zoom(2, around),
      0: whole, Home: () => look(logs.summary.start_s, span()), End: () => look(logs.summary.end_s, span()),
      Escape: logs.cursor != null && !over ? () => putCursor(null) : null,
    }[event.key];
    if (!does) return;
    event.preventDefault();
    does();
  });
}

// ---- search everything ---------------------------------------------------------------------------
