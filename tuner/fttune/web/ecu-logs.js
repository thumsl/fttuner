// fttune, part of the page
// The Logs view's part for the logs the ECU keeps in its own memory: its list, reading one out, how far that is.
// FuelTech's own code makes the log file of what the ECU gives (the program behind the page sees to that); the
// file then opens like any other log. While a log pressed here is read out, a layer lies over the view with how far
// it is and a way to stop it; where the program can make the file early (with the tune read when the ECU connected),
// it opens then, and is read again in place when the file made with the tune read fresh takes its place.

import { $, api, app, esc, fmt, post } from './core.js';
import { t } from './i18n.js';
import { hideLoading, logFacts, logs, openLog, paintLogTabs, showLoading } from './logs.js';
import { notify } from './menu.js';
import { route } from './app.js';

const SHOWN = 5;                       // the newest this many are listed; "Show all" adds the rest under them

// list: the ECU's logs as last read (oldest first); of: the ECU they are of; fetching: the latest reading out, as the
// program tells it; following: this page is waiting for that one to end; pressed: the log asked for on this page (its
// number: the layer is laid for it), or false; early: the file made early that was opened; queued: a log pressed while the tune of the last
// was still being read, read out next
export const ecu = { list: null, of: null, asking: false, all: false, problem: null, fetching: null, following: false, timer: 0,
  pressed: false, early: null, queued: null, painted: null };

const there = () => Boolean(app.info && app.info.connected && app.info.unit);

const over = (state) => !state || ['done', 'failed', 'stopped'].includes(state.stage);

const size = (bytes) => (bytes < 1e6 ? `${fmt(bytes / 1024, 0)} KB` : `${fmt(bytes / 1048576, 1)} MB`);

/** Offer the part (its tab) while an ECU is there, and read its list of logs if it was not read yet (or ``again``). */
export async function openEcuLogs(again = false) {
  logs.ecuThere = there();
  paintLogTabs();
  if (!logs.ecuThere) return;
  if (ecu.of !== app.info.unit.serial) Object.assign(ecu, { list: null, of: app.info.unit.serial, all: false, problem: null });
  const running = app.info.ecu_logs;
  if (running && !over(running) && !ecu.following) follow(running);      // started elsewhere: an agent, another page
  if ((ecu.list && !again) || ecu.asking) { renderEcuLogs(); return; }
  ecu.asking = true;
  renderEcuLogs();
  try {
    ecu.list = (await api('/api/unit/logs')).logs;
    ecu.problem = null;
  } catch (error) {
    ecu.problem = error.message;
    if (!ecu.list) ecu.list = [];
  } finally {
    ecu.asking = false;
  }
  renderEcuLogs();
}

const running = () => (ecu.fetching && !over(ecu.fetching) ? ecu.fetching : null);

const percent = (state) => (state.total ? Math.min(100, Math.floor(state.done / state.total * 100)) : 0);

function rowWords(entry) {
  const now = running();
  if (ecu.queued === entry.log) return t('next');
  if (now && now.log === entry.log) {
    if (now.stage === 'reading the log') return t('read: {percent} %', { percent: percent(now) });
    return now.stage === 'reading the tune' ? t('reading the tune…') : now.stage === 'decoding' ? t('decoding…') : t('reading the list…');
  }
  return [size(entry.bytes), `${fmt(entry.share, entry.share < 10 ? 2 : 1)} %`, entry.slot ? t('map {slot}', { slot: entry.slot }) : null,
    entry.file ? t('already read') : null].filter(Boolean).join(' · ');
}

export function renderEcuLogs() {
  const part = $('ecu-logs');
  if (!logs.ecuThere) return;
  const newest = [...(ecu.list || [])].reverse(), now = running();
  if (logs.ecuCount !== newest.length) { logs.ecuCount = newest.length; paintLogTabs(); }
  const shown = ecu.all ? newest : newest.slice(0, SHOWN);
  const row = (entry) => {
    const busy = Boolean(now && now.log === entry.log);
    const tip = entry.file ? t('Read out before: press to open it') : t('Press to read it out of the ECU and open it');
    return `<button type="button" data-ecu-log="${entry.log}"${busy ? ` class="reading" style="--done:${percent(now)}%"` : ''}` +
      `${entry.file && entry.file === logs.file ? ' aria-current="true"' : ''} data-tip="${esc(tip)}">` +
      `${esc(t('Log {number}', { number: entry.log }))}<small>${esc(rowWords(entry))}</small></button>`;
  };
  const said = ecu.problem ? esc(ecu.problem) : ecu.asking && !ecu.list ? t('Reading the ECU’s list of logs…')
    : ecu.list && !newest.length ? t('The ECU holds no logs.') : '';
  // (its tab names it and counts its logs)
  const html = '<h3>' +
    `<button type="button" class="ghost" id="ecu-newest"${newest.length && !now ? '' : ' disabled'} data-tip="${esc(t('Read the newest log out of the ECU'))}">` +
    `${t('Read newest')}<kbd>R</kbd></button>` +
    `<button type="button" class="ghost" id="ecu-again" aria-label="${esc(t('Read the ECU’s list of logs again'))}" ` +
    `data-tip="${esc(t('Read the ECU’s list of logs again'))}"${ecu.asking ? ' disabled' : ''}>↻</button></h3>` +
    (said ? `<p class="none">${said}</p>` : '') + shown.map(row).join('') +
    (newest.length > SHOWN && !ecu.all ? `<button type="button" class="more" id="ecu-all">${t('Show all {count}', { count: newest.length })}</button>` : '');
  // written only when it says something else: this is painted again and again while a log is read out, and a press
  // is lost on a button that is replaced under it
  if (html !== ecu.painted) { part.innerHTML = html; ecu.painted = html; }
}

const stopIt = async () => {
  try { follow((await post('/api/unit/logs/stop', {})).fetching); } catch { /* the next look says how it stands */ }
};

/** What is being read out: over the view while the log pressed here cannot be shown yet; once its early file is
 *  open, quietly in its line, with Stop; the log's own line again when it is over. */
function paintProgress() {
  const now = running();
  if (!now || (now.early && now.file)) {
    // The layer laid for the reading out goes when that is over. While the file made early is on its way to being
    // shown it stays: opening that file takes the layer over and lifts it, so that it does not go and come back.
    if ($('log-loading').dataset.ecu && (!now || logs.file === now.file)) hideLoading();
    const line = $('log-sub'), facts = logs.summary ? logFacts(logs.summary) : '';
    // on the log's own line, which stays one line: its facts give way, the note and Stop stay whole
    if (now && logs.file === now.file) {
      const says = `${facts}|${now.stopping ? 'stopping' : ''}`;
      // written only when it says something else: a press on Stop is lost on a button that is replaced under it
      if (!line.classList.contains('noted') || line.dataset.says !== says) {
        line.classList.add('noted');
        line.dataset.says = says;
        line.innerHTML = `<span class="sub-facts">${esc(facts)}</span><span class="sub-note"> · <span class="quiet">` +
          `${t('the tune it was recorded with is still being read from the ECU')}</span> · ` +
          `${now.stopping ? `<span class="quiet">${t('stopping…')}</span>` : `<button type="button" class="link" id="ecu-stop">${t('Stop')}</button>`}</span>`;
      }
    } else if (line.classList.contains('noted')) {
      line.classList.remove('noted');
      line.textContent = facts;
    }
    return;
  }
  if (!ecu.pressed) return;                           // started elsewhere: its row says how far it is
  const name = t('Log {number}', { number: now.log == null ? ecu.pressed : now.log });      // it names its log once it has read the list
  // told to stop, it does after what it is at: a piece of the log at once, the tune only when all of it is read
  const doing = now.stopping ? t('Stopping…') : now.stage === 'reading the log'
    ? t('{percent} % ({done} of {total} KB)', { percent: percent(now), done: fmt(now.done / 1024, 0), total: fmt(now.total / 1024, 0) })
    : now.stage === 'reading the tune' ? t('Reading the tune {name} was recorded with…', { name })
      : now.stage === 'decoding' ? t('FuelTech’s code is making a log file of {name}…', { name }) : t('Reading the ECU’s list of logs…');
  showLoading({ what: t('Reading {name} out of the ECU', { name }), doing, share: now.stage === 'reading the log' ? now.done / Math.max(1, now.total) : null,
    cancel: stopIt, ecu: true });
}

function follow(state) {
  clearTimeout(ecu.timer);
  ecu.fetching = state;
  if (!over(state)) {
    ecu.following = true;
    ecu.timer = setTimeout(poll, 300);
  }
  if (state && state.file && state.early && ecu.early !== state.file) {        // there is something to look at already
    ecu.early = state.file;
    marked(state);
    openFile(state.file);
  }
  renderEcuLogs();
  if (app.view === 'logs') paintProgress();
  if (over(state) && ecu.following) {
    ecu.following = false;
    finished(state);
  }
}

/** Mark the row of the log read out with the file the program put it in: the ECU's list is not read again for it. */
function marked(state) {
  const entry = (ecu.list || []).find((one) => one.log === state.log);
  if (entry && state.file) entry.file = state.file;
}

function openFile(file) {
  logs.list = null;                                   // the list of log files has one more: fetch it again
  const target = `#logs/${encodeURIComponent(file)}`;
  if (window.location.hash === target) route(); else window.location.hash = target;
}

async function poll() {
  try {
    follow((await api('/api/unit/logs/fetching')).fetching);
  } catch {
    ecu.timer = setTimeout(poll, 1000);               // the program is busy or gone for a moment: ask again
  }
}

async function finished(told) {
  const state = told || { stage: 'stopped', file: null, problem: null };      // nothing is known of it any more: the ECU went away
  const pressed = ecu.pressed, early = ecu.early;
  ecu.pressed = false;
  ecu.early = null;
  if ($('log-loading').dataset.ecu) hideLoading();
  marked(state);
  renderEcuLogs();
  if (state.file && state.file === early && logs.file === early) {
    await openLog(early, { again: true });            // made again with the tune read fresh: read again in place
  } else if (state.file && (pressed || state.stage === 'done')) openFile(state.file);
  if (state.stage === 'failed' || (state.problem && state.file)) {
    notify(state.file ? state.problem : t('The log could not be read out of the ECU: {why}', { why: state.problem || '' }));
  }
  const next = ecu.queued;
  ecu.queued = null;
  if (next != null) fetchEcuLog(next);
}

/** Read one of the ECU's logs out and open it; one read out before opens at once. One pressed while the tune of the
 *  last is still being read (its early file open) is read out next. */
export async function fetchEcuLog(number) {
  const entry = (ecu.list || []).find((one) => one.log === number), now = running();
  if (entry && entry.file && !(now && now.log === number)) { window.location.hash = `#logs/${encodeURIComponent(entry.file)}`; return; }
  if (now) {
    if (now.early && now.file && now.log !== number) { ecu.queued = number; renderEcuLogs(); }
    return;
  }
  ecu.pressed = number;
  showLoading({ what: t('Reading {name} out of the ECU', { name: t('Log {number}', { number }) }), doing: t('Reading the ECU’s list of logs…'), cancel: stopIt,
    ecu: true });
  try {
    follow((await post('/api/unit/logs/fetch', { logs: [number] })).fetching);
  } catch (error) {
    ecu.pressed = false;
    if ($('log-loading').dataset.ecu) hideLoading();
    notify(t('The log could not be read out of the ECU: {why}', { why: error.message }));
  }
}

function readNewest() {
  const list = ecu.list || [];
  if (list.length) fetchEcuLog(list[list.length - 1].log);
}

export function wireEcuLogs() {
  $('ecu-logs').addEventListener('click', (event) => {
    const log = event.target.closest('button[data-ecu-log]');
    if (log) { fetchEcuLog(Number(log.dataset.ecuLog)); return; }
    if (event.target.closest('#ecu-newest')) readNewest();
    else if (event.target.closest('#ecu-again')) openEcuLogs(true);
    else if (event.target.closest('#ecu-all')) { ecu.all = true; renderEcuLogs(); }
  });
  $('log-sub').addEventListener('click', (event) => { if (event.target.closest('#ecu-stop')) stopIt(); });
  // a log read out before and renamed since opens under its new name
  window.addEventListener('fttune-log-renamed', (event) => {
    for (const entry of ecu.list || []) if (entry.file === event.detail.old) entry.file = event.detail.file;
    if (ecu.early === event.detail.old) ecu.early = event.detail.file;
    renderEcuLogs();
  });
  document.addEventListener('keydown', (event) => {
    if (app.view !== 'logs' || !logs.ecuThere || event.metaKey || event.ctrlKey || event.altKey || event.key.toLowerCase() !== 'r') return;
    const where = event.target instanceof Element ? event.target : null;
    if ((where && where.closest('input, select, textarea, [contenteditable]')) || !$('sheet').hidden) return;
    event.preventDefault();
    readNewest();
  });
  // an ECU that comes or goes, and a reading out started elsewhere, are seen as the page learns of them
  setInterval(() => {
    if (app.view !== 'logs') return;
    const running = app.info && app.info.ecu_logs && !over(app.info.ecu_logs);
    if (there() !== logs.ecuThere || (running && !ecu.following)) openEcuLogs();
  }, 1000);
}
