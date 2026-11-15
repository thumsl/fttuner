// fttune, part of the page
// The Logs view's part for the logs the ECU keeps in its own memory: its list, reading one out, how far that is.
// FuelTech's own code makes the log file of what the ECU gives (the program behind the page sees to that); the
// file then opens like any other log.

import { $, api, app, esc, fmt, post } from './core.js';
import { t } from './i18n.js';
import { logFacts, logs } from './logs.js';
import { notify } from './menu.js';
import { route } from './app.js';

const SHOWN = 5;                       // the newest this many are listed; "Show all" adds the rest under them

// list: the ECU's logs as last read (oldest first); of: the ECU they are of; fetching: the latest reading out, as the
// program tells it; following: this page is waiting for that one to end
export const ecu = { list: null, of: null, asking: false, all: false, problem: null, fetching: null, following: false, timer: 0 };

const there = () => Boolean(app.info && app.info.connected && app.info.unit);

const over = (state) => !state || ['done', 'failed', 'stopped'].includes(state.stage);

const size = (bytes) => (bytes < 1e6 ? `${fmt(bytes / 1024, 0)} KB` : `${fmt(bytes / 1048576, 1)} MB`);

/** Show the part, and read the ECU's list of logs if it was not read yet (or ``again``). */
export async function openEcuLogs(again = false) {
  const part = $('ecu-logs');
  part.hidden = !there();
  if (part.hidden) return;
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
  if (now && now.log === entry.log) {
    if (now.stage === 'reading the log') return t('read: {percent} %', { percent: percent(now) });
    return now.stage === 'reading the tune' ? t('reading the tune…') : now.stage === 'decoding' ? t('decoding…') : t('reading the list…');
  }
  return [size(entry.bytes), `${fmt(entry.share, entry.share < 10 ? 2 : 1)} %`, entry.slot ? t('map {slot}', { slot: entry.slot }) : null,
    entry.file ? t('already read') : null].filter(Boolean).join(' · ');
}

export function renderEcuLogs() {
  const part = $('ecu-logs');
  if (part.hidden) return;
  const newest = [...(ecu.list || [])].reverse(), now = running();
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
  part.innerHTML = `<h3><span>${t('On the ECU')} <span class="quiet">${newest.length || ''}</span></span>` +
    `<button type="button" class="ghost" id="ecu-newest"${newest.length && !now ? '' : ' disabled'} data-tip="${esc(t('Read the newest log out of the ECU'))}">` +
    `${t('Read newest')}<kbd>R</kbd></button>` +
    `<button type="button" class="ghost" id="ecu-again" aria-label="${esc(t('Read the ECU’s list of logs again'))}" ` +
    `data-tip="${esc(t('Read the ECU’s list of logs again'))}"${ecu.asking ? ' disabled' : ''}>↻</button></h3>` +
    (said ? `<p class="none">${said}</p>` : '') + shown.map(row).join('') +
    (newest.length > SHOWN && !ecu.all ? `<button type="button" class="more" id="ecu-all">${t('Show all {count}', { count: newest.length })}</button>` : '');
}

/** What is being read out, in the line under the log's title; the log's own line again when it is over. */
function paintProgress() {
  const now = running();
  if (!now) {
    if ($('ecu-stop')) $('log-sub').textContent = logs.summary ? logFacts(logs.summary) : '';
    return;
  }
  const name = t('Log {number}', { number: now.log == null ? '' : now.log }).trim();
  const words = now.stage === 'reading the log'
    ? t('Reading {name} out of the ECU: {percent} % ({done} of {total} KB)', { name, percent: percent(now),
      done: fmt(now.done / 1024, 0), total: fmt(now.total / 1024, 0) })
    : now.stage === 'reading the tune' ? t('Reading the tune {name} was recorded with…', { name })
      : now.stage === 'decoding' ? t('FuelTech’s code is making a log file of {name}…', { name }) : t('Reading the ECU’s list of logs…');
  $('log-sub').innerHTML = `${esc(words)} · <button type="button" class="link" id="ecu-stop">${t('Stop')}</button>`;
}

function follow(state) {
  clearTimeout(ecu.timer);
  ecu.fetching = state;
  if (!over(state)) {
    ecu.following = true;
    ecu.timer = setTimeout(poll, 300);
  }
  renderEcuLogs();
  if (app.view === 'logs') paintProgress();
  if (over(state) && ecu.following) {
    ecu.following = false;
    finished(state);
  }
}

async function poll() {
  try {
    follow((await api('/api/unit/logs/fetching')).fetching);
  } catch {
    ecu.timer = setTimeout(poll, 1000);               // the program is busy or gone for a moment: ask again
  }
}

async function finished(state) {
  if (state.stage === 'failed') notify(t('The log could not be read out of the ECU: {why}', { why: state.problem || '' }));
  await openEcuLogs(true);                            // what is read now says so
  if (state.stage !== 'done' || !state.file) return;
  logs.list = null;                                   // the list of log files has one more: fetch it again
  const target = `#logs/${encodeURIComponent(state.file)}`;
  if (window.location.hash === target) route(); else window.location.hash = target;
}

/** Read one of the ECU's logs out and open it; one read out before opens at once. */
export async function fetchEcuLog(number) {
  if (running()) return;
  const entry = (ecu.list || []).find((one) => one.log === number);
  if (entry && entry.file) { window.location.hash = `#logs/${encodeURIComponent(entry.file)}`; return; }
  try {
    follow((await post('/api/unit/logs/fetch', { logs: [number] })).fetching);
  } catch (error) {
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
  $('log-sub').addEventListener('click', async (event) => {
    if (!event.target.closest('#ecu-stop')) return;
    try { follow((await post('/api/unit/logs/stop', {})).fetching); } catch { /* the next look says how it stands */ }
  });
  document.addEventListener('keydown', (event) => {
    if (app.view !== 'logs' || $('ecu-logs').hidden || event.metaKey || event.ctrlKey || event.altKey || event.key.toLowerCase() !== 'r') return;
    const where = event.target instanceof Element ? event.target : null;
    if ((where && where.closest('input, select, textarea, [contenteditable]')) || !$('sheet').hidden) return;
    event.preventDefault();
    readNewest();
  });
  // an ECU that comes or goes, and a reading out started elsewhere, are seen as the page learns of them
  setInterval(() => {
    if (app.view !== 'logs') return;
    const running = app.info && app.info.ecu_logs && !over(app.info.ecu_logs);
    if (there() === $('ecu-logs').hidden || (running && !ecu.following)) openEcuLogs();
  }, 1000);
}
