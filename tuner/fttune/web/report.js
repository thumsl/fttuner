// fttune, part of the page
// A report to fttuner's developer, to find out why an ECU does not connect or what failed: what fttune says of this
// computer and the ECU (/api/report, report.py: the USB devices, the versions, the failures, the end of its log),
// what the browser knows, and a note of the person's own. All of it is shown before it is sent, and the page sends
// it, to the developer's own server (tuner/deploy/report); fttune itself sends nothing anywhere.

import { $, api, app, BACKEND, esc, PAGE, store } from './core.js';
import { lang, t } from './i18n.js';
import { sheetKind, showSheet } from './dialogs.js';

export const REPORTS = 'https://tuner.thums.com.br/report';
const SEEN = 'fttune-report-seen';        // the failures a report was offered for: "<fttune's start>:<how many>"

const report = { why: null, fttune: undefined, note: '', raw: false, sending: false, sent: null, said: null };

// ---- the button in the top row: while no ECU is found, and after a failure ---------------------------------------

function seenCount(failures) {
  const [since, count] = String(store.get(SEEN) || '').split(':').map(Number);
  return since === failures.since ? count : 0;
}

/** Why the top row offers a report now: 'waiting' (no ECU found on USB), 'failure' (fttune met one it did not
 *  offer a report for yet), or null. */
export function offered() {
  const info = app.info;
  if (!info || app.down) return null;
  if (info.source === 'usb' && !info.connected) return 'waiting';
  const failures = info.failures;
  return failures && failures.count > seenCount(failures) ? 'failure' : null;
}

export function paintReportButton() {
  const button = $('report-open'), why = offered();
  if (button.hidden !== !why) button.hidden = !why;
  if (why && button.dataset.why !== why) {
    button.dataset.why = why;
    button.dataset.tip = why === 'failure'
      ? t('Something failed. Send a report on it to fttuner’s developer')
      : t('No ECU found. Send a report of what is connected to this computer to fttuner’s developer');
  }
}

function markSeen() {
  const failures = app.info && app.info.failures;
  if (failures) store.set(SEEN, `${failures.since}:${failures.count}`);
}

// ---- the sheet -----------------------------------------------------------------------------------------------------

/** What is sent: the person's note, what the page and the browser know, and what fttune said (or why it said
 *  nothing: an fttune that does not answer, or one older than this page). */
function payload() {
  return {
    report: 1, why: report.why, note: report.note.trim(), made: new Date().toISOString(),
    page: {
      page: PAGE, from: window.location.origin, backend: BACKEND || window.location.origin, language: lang(),
      browser: navigator.userAgent, platform: navigator.platform, reach: app.reach || null,
      fttune_answers: Boolean(app.info) && !app.down,
    },
    fttune: report.fttune || null,
  };
}

/** One line each of what the report holds, in words. */
function facts(fttune) {
  if (report.fttune === undefined) return [t('Asking fttune what it knows…')];
  if (!fttune) return [t('fttune does not answer this page: the report holds what the browser knows.')];
  if (fttune.unavailable) {
    return [t('This fttune is older than the page and says little: {why}', { why: fttune.unavailable }),
      t('fttune {version}', { version: fttune.version || '?' })];
  }
  const lines = [t('fttune {version} on {system}', { version: fttune.fttune.version, system: fttune.system.platform })];
  const usb = fttune.usb;
  if (usb.error) lines.push(t('USB devices could not be listed: {why}', { why: usb.error }));
  else {
    const ours = usb.devices.filter((device) => device.name).map((device) => `${device.id} (${device.name})`);
    lines.push(ours.length
      ? t('{count} USB devices; FuelTech’s: {list}', { count: usb.devices.length, list: ours.join(', ') })
      : t('{count} USB devices, none of them FuelTech’s', { count: usb.devices.length }));
  }
  const ecu = fttune.ecu, said = ecu.said;
  if (said) {
    lines.push(t('{product}, firmware {firmware}, map format {format}',
      { product: said.name || t('product {number}', { number: said.product }), firmware: said.firmware, format: said.map_format }));
  }
  if (ecu.problem) lines.push(t('Not connected: {why}', { why: ecu.problem }));
  if (ecu.settings) lines.push(ecu.settings);
  lines.push(fttune.failures.length
    ? t('{count} failures since fttune started; the latest: {what}', { count: fttune.failures.length, what: fttune.failures[0].text })
    : t('No failures since fttune started'));
  lines.push(fttune.log ? t('The last {count} lines of fttune’s log', { count: fttune.log.lines })
    : t('No log of fttune’s: run from its folder, it writes to its terminal'));
  return lines;
}

function paint() {
  const box = $('report-note'), typing = box && document.activeElement === box;
  const sent = report.sent !== null;
  const body = `<p class="sheet-lead">${esc(t('This goes to fttuner’s developer, to find out why an ECU does not connect or what failed. It holds what is connected to this computer’s USB, the versions of fttune and the system, the failures fttune met and the end of its log; nothing of your tunes, nor the ECU’s serial number.'))}</p>
    <label class="report-note"><span>${esc(t('Anything to add'))}</span><textarea id="report-note" rows="3" ${sent ? 'disabled' : ''}
      placeholder="${esc(t('Your ECU and its firmware, what you were doing, and how to reach you'))}"></textarea></label>
    <h3>${esc(t('What is sent'))}</h3>
    <ul class="report-facts">${facts(report.fttune).map((line) => `<li>${esc(line)}</li>`).join('')}</ul>
    <button type="button" class="at-unfold" data-report="raw" aria-expanded="${report.raw}"><span class="twist"></span>${esc(t('All of it, as it is sent'))}</button>
    <pre class="report-raw" ${report.raw ? '' : 'hidden'}>${report.raw ? esc(JSON.stringify(payload(), null, 1)) : ''}</pre>
    <p class="report-said" data-kind="${report.said ? report.said.kind : ''}">${report.said ? esc(report.said.text) : ''}</p>`;
  const waiting = report.fttune === undefined || report.sending;
  const actions = sent ? `<button type="button" class="primary" data-close>${esc(t('Close'))}</button>`
    : `<button type="button" class="ghost" data-close>${esc(t('Cancel'))}</button>
      <button type="button" class="ghost" data-report="copy" ${waiting ? 'disabled' : ''}>${esc(t('Copy'))}</button>
      <button type="button" class="primary" data-report="send" ${waiting ? 'disabled' : ''}>${esc(report.sending ? t('Sending…') : t('Send'))}</button>`;
  showSheet('report', t('Send a report'), body, actions);
  const note = $('report-note');
  note.value = report.note;
  if (typing) { note.focus(); note.setSelectionRange(note.value.length, note.value.length); }
}

/** Open the sheet: ``why`` is what led to it ('waiting', 'failure', 'menu', 'away'), and goes with the report. */
export async function openReport(why) {
  Object.assign(report, { why, fttune: undefined, note: '', raw: false, sending: false, sent: null, said: null });
  markSeen();                                         // offered and taken up: the button goes until the next failure
  paintReportButton();
  paint();
  let fttune = null;
  if (app.info && !app.down) {
    try {
      fttune = await api('/api/report');
    } catch (error) {                                 // an fttune older than this page: what its state says
      fttune = { unavailable: error.message, version: app.info.version, state: { source: app.info.source,
        connected: app.info.connected, problem: app.info.problem, unit: app.info.unit, page: app.info.page } };
    }
  }
  if (report.why !== why || sheetKind() !== 'report') return;
  report.fttune = fttune;
  paint();
}

async function send() {
  report.sending = true;
  report.said = null;
  paint();
  try {
    const reply = await fetch(REPORTS, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload()) });
    let answer = {};
    try { answer = await reply.json(); } catch { /* not JSON */ }
    if (!reply.ok) throw new Error(answer.error || `${reply.status}`);
    report.sent = answer.id;
    report.said = { kind: 'good', text: t('Sent, thank you. Its number is {id}, should you write about it.', { id: answer.id }) };
  } catch (error) {
    report.said = { kind: 'bad', text: t('It could not be sent ({why}). Copy it, and send it to fttuner’s developer yourself.', { why: error.message }) };
  }
  report.sending = false;
  if (sheetKind() === 'report') paint();
}

async function copy() {
  const text = JSON.stringify(payload(), null, 1);
  try {
    await navigator.clipboard.writeText(text);
    report.said = { kind: '', text: t('Copied: paste it into a message to fttuner’s developer.') };
  } catch {
    report.raw = true;                                // no clipboard here: shown whole, to be chosen and copied
    report.said = { kind: '', text: t('Choose all of it above and copy it.') };
  }
  paint();
}

export function wireReport() {
  $('report-open').addEventListener('click', () => openReport(offered() || 'menu'));
  $('away-report').addEventListener('click', () => openReport('away'));
  $('sheet').addEventListener('input', (event) => { if (event.target.id === 'report-note') report.note = event.target.value; });
  $('sheet').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-report]');
    if (!button || button.disabled || sheetKind() !== 'report') return;
    const what = button.dataset.report;
    if (what === 'raw') { report.raw = !report.raw; paint(); }
    else if (what === 'copy') copy();
    else if (what === 'send') send();
  });
}
