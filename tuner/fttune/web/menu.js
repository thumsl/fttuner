// fttune, part of the page
// The menu beside the name, the note under the top bar, the busy line, and opening a tune file.

import { $, api, app, backend, MAC, post, withLanguage } from './core.js';
import { t } from './i18n.js';
import { refresh } from './connection.js';
import { afterEdit, sendEdit, undoEdit } from './editing.js';
import { addLogFiles, logs, saveLog } from './logs.js';
import { openSend, resumeSend } from './sending.js';
import { openAgent, openChanges, openPrefs, openUnits, repaintOpen } from './dialogs.js';
import { openDifferences } from './differences.js';
import { openReport } from './send-report.js';

// sure: "Discard all changes" was pressed once and asks to be pressed again;
// saving: the changes are being written to the ECU's flash right now
export const menu = { sure: false, saving: false };

export const working = { count: 0 };

/** Tell something that is not about the table on screen: a note under the top bar that stays until it is closed.
 *  ``actions``: buttons beside it, each { label, run } (a function; the first is the main one) or { label, href }
 *  (a page that opens beside this one). */
export function notify(message, actions = []) {
  $('notice-text').textContent = message;
  const acts = $('notice-acts');
  acts.replaceChildren(...actions.map((action, at) => {
    const element = document.createElement(action.href ? 'a' : 'button');
    element.className = at === 0 && action.run ? 'primary' : 'ghost';
    element.textContent = action.label;
    if (action.href) Object.assign(element, { href: action.href, target: '_blank', rel: 'noopener' });
    else Object.assign(element, { type: 'button', onclick: action.run });
    return element;
  }));
  acts.hidden = !actions.length;
  $('notice').hidden = false;
}

export function hideNotice(only) {
  if (only === undefined || $('notice-text').textContent === only) $('notice').hidden = true;
}

/** Show that something is being done until it is: a line along the top at once, and words if it takes a while. */
export async function busyWith(words, work) {
  working.count += 1;
  $('busy').hidden = false;
  const later = setTimeout(() => notify(words), 350);
  try {
    return await work();
  } finally {
    clearTimeout(later);
    hideNotice(words);
    working.count -= 1;
    if (!working.count) $('busy').hidden = true;
  }
}

/** Which entries of the menu can be used right now, and the count of changes that are not saved. */
export function paintMenu() {
  const info = app.info, edit = info ? info.edit : { can: false, changes: [], undo: 0 };
  const changes = edit.changes.length, some = edit.can && changes > 0, count = changes;
  // live: what is on show is the ECU's own tune, and a change goes to the ECU as it is made. Then there is no
  // file to save or check; the changes are saved to the ECU (its flash), or the ECU is put back.
  const live = Boolean(edit.live), agent = info ? info.agent : null, there = Boolean(info && info.connected);
  // the ECU's tune kept while the ECU is away, when it is what is on show; waiting: the ECU is back, and what was
  // changed in it has yet to be written or given up
  const copy = info && info.copy && info.copy.shown ? info.copy : null, waiting = Boolean(copy && copy.waiting);
  const compare = info ? info.differences : null, demo = info ? info.demo : null;
  // a tune can be saved as a file whatever it is: a file, an ECU's own once its settings are read, or the one kept
  const tune = Boolean(info && info.map && (!live || info.unit_settings.known));
  const usable = { 'open-tune': true, 'open-log': true, 'save-log': app.view === 'logs' && Boolean(logs.file), save: tune, check: some && !live && !copy, keep: some && live, changes: changes > 0,
    undo: edit.can && edit.undo > 0, discard: some, 'close-tune': Boolean(info && info.viewing), send: Boolean(info && info.send),
    differences: Boolean(compare && compare.can), agent: Boolean(agent && there), 'ecu-logs': there, prefs: true, units: true, report: true,
    'demo-unplug': true, 'demo-plug': true, 'demo-cycle': true };
  for (const entry of $('menu-list').querySelectorAll('[data-act]')) {
    entry.disabled = !usable[entry.dataset.act];
    if (entry.dataset.act === 'close-tune') entry.hidden = !usable['close-tune'];
    if (entry.dataset.act === 'ecu-logs') entry.hidden = !there;
    if (entry.dataset.act === 'check') entry.hidden = live || Boolean(copy);
    if (entry.dataset.act === 'save') entry.querySelector('kbd').hidden = live;       // there the key saves to the ECU
    if (entry.dataset.act === 'keep') entry.hidden = !live;
    if (entry.dataset.act === 'differences') {              // a tune file, or the tune kept, held against the ECU's own
      entry.hidden = !there || !(info.viewing || copy);
      entry.title = compare && !compare.can ? compare.why || '' : t('What differs, to choose what is written to the ECU');
    }
    if (entry.dataset.act === 'demo-unplug') entry.hidden = !(demo && demo.plugged);
    if (entry.dataset.act === 'demo-plug' || entry.dataset.act === 'demo-cycle') entry.hidden = !(demo && !demo.plugged);
    if (entry.dataset.act === 'send') {
      entry.hidden = !there;
      if (usable.send) {
        // always there with an ECU: when a tune cannot be sent yet, choosing it says what is missing
        entry.textContent = info.viewing ? t('Send this tune to the ECU…') : t('Send a tune to the ECU…');
        entry.title = info.send.can ? t('Into a map slot that is not in use; checked by reading it back')
          : info.send.rehearse ? t('Writing to this ECU is locked; a sending can be rehearsed, which only reads') : info.send.why || '';
      }
    }
    if (entry.dataset.act === 'agent') {
      // an agent (over MCP) changes nothing of the ECU's tune until this is switched on, here or by the preferences
      entry.hidden = !usable.agent;
      entry.textContent = agent && agent.on ? t('✓ Agent may change the tune…') : t('Agent…');
      entry.title = !agent ? '' : !agent.can ? agent.why || '' : t('{limits}; in the ECU’s working memory only', { limits: howFar(agent.limits) });
    }
    if (entry.dataset.act === 'discard') {
      const asking = menu.sure && some;
      entry.classList.toggle('sure', asking);
      entry.textContent = live
        ? (asking ? (count === 1 ? t('Put back {count} change on the ECU? Press again', { count }) : t('Put back {count} changes on the ECU? Press again', { count })) : t('Put the ECU back as it was'))
        : (asking ? (count === 1 ? t('Discard {count} change? Press again', { count }) : t('Discard {count} changes? Press again', { count })) : t('Discard all changes'));
    }
  }
  const part = $('menu-list').querySelector('[data-part="ecu"]');
  if (part) part.hidden = !there && !demo;
  $('unsaved').hidden = changes === 0 && !waiting;
  $('unsaved').classList.toggle('live', live || waiting);
  // the count stays whatever the width; the words go when the window is narrow (see .roomy in the style sheet)
  $('unsaved').innerHTML = waiting ? t('<span class="roomy">Write to the </span>ECU…')
    : live ? (count === 1 ? t('{count}<span class="roomy"> change not saved</span>', { count }) : t('{count}<span class="roomy"> changes not saved</span>', { count }))
      : copy ? (count === 1 ? t('{count}<span class="roomy"> change for the ECU</span>', { count }) : t('{count}<span class="roomy"> changes for the ECU</span>', { count }))
        : (count === 1 ? t('{count}<span class="roomy"> unsaved change</span>', { count }) : t('{count}<span class="roomy"> unsaved changes</span>', { count }));
  $('unsaved').setAttribute('aria-label', $('unsaved').textContent);      // the same words, also where they are not shown
  $('unsaved').title = waiting ? t('The ECU is back, and your tune differs from its own: choose what is written to it')
    : live ? t('The engine runs on them already, from the ECU’s working memory: gone when the ignition is switched off, unless saved. Click to see them')
      : copy ? t('Made while the ECU is away, and kept on this computer. When it is back you choose what is written to it. Click to see them')
        : t('Click to see what was changed');
  // saving them to the ECU: one press, and always in the same place while the ECU's tune can be changed
  const save = $('save-unit'), keys = MAC ? '⌘S' : 'Ctrl+S';
  save.hidden = !live;
  save.disabled = !some || menu.saving;
  save.title = !some ? t('No changes to save') : count === 1
    ? t('Write the change into the ECU’s flash, so that it outlasts the ignition ({keys})', { keys })
    : t('Write the {count} changes into the ECU’s flash, so that they outlast the ignition ({keys})', { count, keys });
  $('agent-on').hidden = !(agent && agent.on);
  // autotune while it runs, on every view: how many cells it changed; a click goes to its screen
  const tuning = info && info.autotune, pill = $('autotune-on');
  pill.hidden = !(tuning && tuning.state === 'running');
  if (!pill.hidden) {
    const changed = tuning.changed || 0;
    $('autotune-count').textContent = String(changed);
    pill.title = tuning.who === 'agent'
      ? (changed === 1 ? t('An agent’s autotune is running: {count} cell changed. Click to see it', { count: changed }) : t('An agent’s autotune is running: {count} cells changed. Click to see it', { count: changed }))
      : (changed === 1 ? t('Autotune is running: {count} cell changed. Click to see it', { count: changed }) : t('Autotune is running: {count} cells changed. Click to see it', { count: changed }));
    pill.setAttribute('aria-label', pill.title);
  }
  repaintOpen();
}

/** How far an agent may move a cell, in words. */
export function howFar(limits, short = false) {
  if (limits.free) return short ? t('no limit') : t('no limit on how far a cell is moved');
  return short ? t('{step} % / {degrees}° a change', { step: limits.step, degrees: limits.degrees })
    : t('a cell by {step} % (ignition {degrees}°) at a time, {total} % ({degrees_total}°) in all',
      { step: limits.step, degrees: limits.degrees, total: limits.total, degrees_total: limits.degrees_total });
}

/** Save the changes made to the unit's tune: write them into its flash. */
async function saveToUnit() {
  if (menu.saving) return;
  if (!app.info || !app.info.edit.live || !app.info.edit.changes.length) { notify(t('There are no changes to save.')); return; }
  menu.saving = true;
  paintMenu();
  try {
    const answer = await busyWith(t('Saving to the ECU…'), () => sendEdit('keep', {}));
    const said = answer ? null : $('cells-said').textContent || t('The changes could not be saved to the ECU.');
    await afterEdit();                                      // what is saved and what is not, as the ECU has it now
    if (said) { notify(said); return; }
    const done = answer.kept_on_unit.length ? t('Saved to the ECU: {what}.', { what: answer.kept_on_unit.join(', ') }) : t('There was nothing to save.');
    notify(done);
    setTimeout(() => hideNotice(done), 5000);               // that it went well need not stay; that it did not, does
  } finally {
    menu.saving = false;
    paintMenu();
  }
}

export function openMenu(open) {
  $('menu-list').hidden = !open;
  $('menu-open').setAttribute('aria-expanded', String(open));
  menu.sure = false;
  paintMenu();
  if (open) {
    const first = $('menu-list').querySelector('[data-act]:not(:disabled)');
    if (first) first.focus();
  }
}

/** Encode the changed tune as an ECU would be sent it, and say what comes of it. */
export async function checkEdit() {
  const waiting = t('Checking the changed tune…');
  notify(waiting);
  $('busy').hidden = false;
  working.count += 1;
  try {
    const found = await api('/api/edit/check');
    notify(found.summary + (found.differs.length ? ` ${t('Sent differently: {what}.', { what: found.differs.join(', ') })}` : '') +
      (found.fix_up_would_alter.length ? ` ${t('FT Manager would also change: {what}.', { what: found.fix_up_would_alter.join(', ') })}` : ''));
  } catch (error) {
    notify(t('The check could not be made: {error}.', { error: error.message }));
  } finally {
    working.count -= 1;
    if (!working.count) $('busy').hidden = true;
  }
}

/** What the save key does: the changes to an ECU's own tune are saved to the ECU, any other tune as a file. */
export function saveTune() {
  if (app.info && app.info.edit.live) { saveToUnit(); return; }
  saveTuneFile();
}

/** Download the tune on show, with what was changed in it, as a tune file. */
export function saveTuneFile() {
  if (!app.info || !app.info.map) { notify(t('There is no tune here to save as a file.')); return; }
  const link = document.createElement('a');
  link.href = backend('/api/edit/save');
  link.download = '';
  document.body.appendChild(link);
  link.click();
  link.remove();
}

export async function menuAct(what) {
  if (what === 'discard' && !menu.sure) {                  // everything would be gone: it asks once more, in place
    menu.sure = true;
    paintMenu();
    return;
  }
  openMenu(false);
  if (what === 'open-tune') $('tune-file').click();
  else if (what === 'open-log') $('log-file').click();
  else if (what === 'save-log') saveLog();
  else if (what === 'save') saveTuneFile();
  else if (what === 'keep') await saveToUnit();
  else if (what === 'differences') openDifferences();
  else if (what.startsWith('demo-')) {                    // the simulated ECU's cable, to rehearse a real one's going away
    try { await post('/api/demo/cable', { plugged: what !== 'demo-unplug', cycled: what === 'demo-cycle' }); } catch (error) { notify(error.message); }
    await refresh();
  }
  else if (what === 'changes') openChanges();
  else if (what === 'prefs') openPrefs();
  else if (what === 'units') openUnits();
  else if (what === 'report') openReport('menu');
  else if (what === 'agent') openAgent(true);
  else if (what === 'send') openSend();
  else if (what === 'ecu-logs') window.location.hash = '#logs';       // the Logs view, whose list starts with the ECU's
  else if (what === 'check') await checkEdit();
  else if (what === 'undo') await undoEdit();
  else if (what === 'discard') { if (await sendEdit('revert', {})) await afterEdit(); }
  else if (what === 'close-tune') {
    try { await fetch(backend('/api/tune/close'), { method: 'POST', headers: withLanguage() }); } catch { /* refresh shows what is true */ }
    await refresh();
  }
}

export function wireMenu() {
  // the keys as this computer has them: ⌘ on a Mac, Ctrl elsewhere
  for (const key of document.querySelectorAll('[data-keys]')) key.textContent = MAC ? `⌘${key.dataset.keys}` : `Ctrl+${key.dataset.keys}`;
  $('spot-open').title = t('Search everything ({keys} or /)', { keys: MAC ? '⌘K' : 'Ctrl+K' });
  $('menu-open').addEventListener('click', () => openMenu($('menu-list').hidden));
  // what was changed, laid out: not the menu. (Once the ECU is back with something to decide: what sets them apart.)
  $('unsaved').addEventListener('click', () => {
    const copy = app.info && app.info.copy;
    if (copy && copy.shown && copy.waiting) openDifferences(); else openChanges();
  });
  $('agent-on').addEventListener('click', () => openAgent());     // its switch and its limits: a click alone stops nothing
  $('save-unit').addEventListener('click', saveToUnit);
  $('autotune-on').addEventListener('click', () => { window.location.hash = '#autotune'; });
  $('notice-close').addEventListener('click', () => hideNotice());
  $('menu-list').addEventListener('click', (event) => {
    const entry = event.target.closest('[data-act]');
    if (entry && !entry.disabled) menuAct(entry.dataset.act);
  });
  $('menu-list').addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      openMenu(false);
      $('menu-open').focus();
      return;
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    const entries = [...$('menu-list').querySelectorAll('[data-act]:not(:disabled):not([hidden])')];
    const at = entries.indexOf(document.activeElement);
    if (entries.length) entries[(at + (event.key === 'ArrowDown' ? 1 : entries.length - 1) + entries.length) % entries.length].focus();
  });
  document.addEventListener('mousedown', (event) => {
    if (!$('menu-list').hidden && !event.target.closest('#menu')) openMenu(false);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !$('notice').hidden && $('menu-list').hidden) hideNotice();
    if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) return;
    const key = event.key.toLowerCase();
    if (key === 'o') { event.preventDefault(); $('tune-file').click(); }
    if (key === 's') { event.preventDefault(); saveTune(); }
  });
  $('tune-file').addEventListener('change', (event) => {
    if (event.target.files[0]) openTuneFile(event.target.files[0]);
    event.target.value = '';
  });
  $('log-file').addEventListener('change', (event) => {
    addLogFiles([...event.target.files]);
    event.target.value = '';                           // so the same file can be picked again
  });
}

// ---- live data -----------------------------------------------------------------------------------

/** Hand a tune file picked or dropped on the page to the app and show it. */
export async function openTuneFile(file) {
  hideNotice();
  await busyWith(t('Opening {name}…', { name: file.name }), async () => {
    try {
      const reply = await fetch(backend(`/api/tune/open?name=${encodeURIComponent(file.name)}`),
        { method: 'POST', headers: withLanguage({ 'Content-Type': 'application/octet-stream' }), body: file });
      const answer = await reply.json();
      if (!reply.ok) throw new Error(answer.error || t('error {status}', { status: reply.status }));
    } catch (error) {
      notify(error instanceof TypeError ? t('{name} could not be handed to fttune (is it still running?).', { name: file.name }) : `${error.message}.`);
      return;
    }
    if (!window.location.hash.startsWith('#tables')) window.location.hash = '#tables';
    await refresh();
    resumeSend();                                         // the file was opened in order to send it: on with that
  });
}
