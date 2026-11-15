// fttune, part of the page
// The menu beside the name, the note under the top bar, the busy line, and opening a tune file.

import { $, api, app, MAC } from './core.js';
import { refresh } from './connection.js';
import { afterEdit, sendEdit, undoEdit } from './editing.js';
import { addLogFiles } from './logs.js';
import { openSend, resumeSend } from './sending.js';
import { openAgent, openChanges, openPrefs, repaintOpen } from './dialogs.js';

// sure: "Discard all changes" was pressed once and asks to be pressed again;
// saving: the changes are being written to the ECU's flash right now
export const menu = { sure: false, saving: false };

export const working = { count: 0 };

/** Tell something that is not about the table on screen: a note under the top bar that stays until it is closed. */
export function notify(message) {
  $('notice-text').textContent = message;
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
  const changes = edit.changes.length, some = edit.can && changes > 0;
  // live: what is on show is the ECU's own tune, and a change goes to the ECU as it is made. Then there is no
  // file to save or check; the changes are saved to the ECU (its flash), or the ECU is put back.
  const live = Boolean(edit.live), agent = info ? info.agent : null, there = Boolean(info && info.connected);
  const usable = { 'open-tune': true, 'open-log': true, save: some && !live, check: some && !live, keep: some && live, changes: changes > 0,
    undo: edit.can && edit.undo > 0, discard: some, 'close-tune': Boolean(info && info.viewing), send: Boolean(info && info.send),
    agent: Boolean(agent && there), prefs: true };
  for (const entry of $('menu-list').querySelectorAll('[data-act]')) {
    entry.disabled = !usable[entry.dataset.act];
    if (entry.dataset.act === 'close-tune') entry.hidden = !usable['close-tune'];
    if (entry.dataset.act === 'save' || entry.dataset.act === 'check') entry.hidden = live;
    if (entry.dataset.act === 'keep') entry.hidden = !live;
    if (entry.dataset.act === 'send') {
      entry.hidden = !there;
      if (usable.send) {
        // always there with an ECU: when a tune cannot be sent yet, choosing it says what is missing
        entry.textContent = info.viewing ? 'Send this tune to the ECU…' : 'Send a tune to the ECU…';
        entry.title = info.send.can ? 'Into a map slot that is not in use; checked by reading it back'
          : info.send.rehearse ? 'Writing to this ECU is locked; a sending can be rehearsed, which only reads' : info.send.why || '';
      }
    }
    if (entry.dataset.act === 'agent') {
      // an agent (over MCP) changes nothing of the ECU's tune until this is switched on, here or by the preferences
      entry.hidden = !usable.agent;
      entry.textContent = agent && agent.on ? '✓ Agent may change the tune…' : 'Agent…';
      entry.title = !agent ? '' : !agent.can ? agent.why || '' : `${howFar(agent.limits)}; in the ECU’s working memory only`;
    }
    if (entry.dataset.act === 'discard') {
      entry.classList.toggle('sure', menu.sure && some);
      const many = `${changes} change${changes === 1 ? '' : 's'}`;
      entry.textContent = live ? (menu.sure && some ? `Put back ${many} on the ECU? Press again` : 'Put the ECU back as it was')
        : menu.sure && some ? `Discard ${many}? Press again` : 'Discard all changes';
    }
  }
  const part = $('menu-list').querySelector('[data-part="ecu"]');
  if (part) part.hidden = !there;
  $('unsaved').hidden = changes === 0;
  $('unsaved').classList.toggle('live', live);
  // the count stays whatever the width; the words go when the window is narrow (see .roomy in the style sheet)
  $('unsaved').innerHTML = `${changes}<span class="roomy">${live ? ` change${changes === 1 ? '' : 's'} not saved` : ` unsaved change${changes === 1 ? '' : 's'}`}</span>`;
  $('unsaved').setAttribute('aria-label', live ? `${changes} change${changes === 1 ? '' : 's'} not saved` : `${changes} unsaved change${changes === 1 ? '' : 's'}`);
  $('unsaved').title = live ? 'The engine runs on them already, from the ECU’s working memory: gone when the ignition is switched off, unless saved. Click to see them'
    : 'Click to see what was changed';
  // saving them to the ECU: one press, and always in the same place while the ECU's tune can be changed
  const save = $('save-unit');
  save.hidden = !live;
  save.disabled = !some || menu.saving;
  save.title = some ? `Write the ${changes === 1 ? 'change' : `${changes} changes`} into the ECU’s flash, so that ${changes === 1 ? 'it outlasts' : 'they outlast'} the ignition (${MAC ? '⌘S' : 'Ctrl+S'})`
    : 'No changes to save';
  $('agent-on').hidden = !(agent && agent.on);
  repaintOpen();
}

/** How far an agent may move a cell, in words. */
export function howFar(limits, short = false) {
  if (limits.free) return short ? 'no limit' : 'no limit on how far a cell is moved';
  return short ? `${limits.step} % / ${limits.degrees}° a change`
    : `a cell by ${limits.step} % (ignition ${limits.degrees}°) at a time, ${limits.total} % (${limits.degrees_total}°) in all`;
}

/** Save the changes made to the unit's tune: write them into its flash. */
async function saveToUnit() {
  if (menu.saving) return;
  if (!app.info || !app.info.edit.live || !app.info.edit.changes.length) { notify('There are no changes to save.'); return; }
  menu.saving = true;
  paintMenu();
  try {
    const answer = await busyWith('Saving to the ECU\u2026', () => sendEdit('keep', {}));
    const said = answer ? null : $('cells-said').textContent || 'The changes could not be saved to the ECU.';
    await afterEdit();                                      // what is saved and what is not, as the ECU has it now
    if (said) { notify(said); return; }
    const done = answer.kept_on_unit.length ? `Saved to the ECU: ${answer.kept_on_unit.join(', ')}.` : 'There was nothing to save.';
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

/** Have FuelTech's own code read the changed tune, and say what it makes of it. */
export async function checkEdit() {
  const waiting = 'Checking with FuelTech’s own code…';
  notify(waiting);
  $('busy').hidden = false;
  working.count += 1;
  try {
    const found = await api('/api/edit/check');
    notify(found.summary + (found.differs.length ? ` Sent differently: ${found.differs.join(', ')}.` : '') +
      (found.fix_up_would_alter.length ? ` FT Manager would also change: ${found.fix_up_would_alter.join(', ')}.` : ''));
  } catch (error) {
    notify(`The check could not be made: ${error.message}.`);
  } finally {
    working.count -= 1;
    if (!working.count) $('busy').hidden = true;
  }
}

/** Download the tune with its changes as a tune file. */
export function saveTune() {
  if (app.info && app.info.edit.live) { saveToUnit(); return; }      // no file: what is saved is the unit
  if (!app.info || !app.info.edit.can || !app.info.edit.changes.length) { notify('There are no changes to save.'); return; }
  const link = document.createElement('a');
  link.href = '/api/edit/save';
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
  else if (what === 'save') saveTune();
  else if (what === 'keep') await saveToUnit();
  else if (what === 'changes') openChanges();
  else if (what === 'prefs') openPrefs();
  else if (what === 'agent') openAgent(true);
  else if (what === 'send') openSend();
  else if (what === 'check') await checkEdit();
  else if (what === 'undo') await undoEdit();
  else if (what === 'discard') { if (await sendEdit('revert', {})) await afterEdit(); }
  else if (what === 'close-tune') {
    try { await fetch('/api/tune/close', { method: 'POST' }); } catch { /* refresh shows what is true */ }
    await refresh();
  }
}

export function wireMenu() {
  // the keys as this computer has them: ⌘ on a Mac, Ctrl elsewhere
  for (const key of document.querySelectorAll('[data-keys]')) key.textContent = MAC ? `⌘${key.dataset.keys}` : `Ctrl+${key.dataset.keys}`;
  $('spot-open').title = `Search everything (${MAC ? '⌘K' : 'Ctrl+K'} or /)`;
  $('menu-open').addEventListener('click', () => openMenu($('menu-list').hidden));
  $('unsaved').addEventListener('click', openChanges);            // what was changed, laid out: not the menu
  $('agent-on').addEventListener('click', () => openAgent());     // its switch and its limits: a click alone stops nothing
  $('save-unit').addEventListener('click', saveToUnit);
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
  await busyWith(`Opening ${file.name}\u2026`, async () => {
    try {
      const reply = await fetch(`/api/tune/open?name=${encodeURIComponent(file.name)}`,
        { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file });
      const answer = await reply.json();
      if (!reply.ok) throw new Error(answer.error || `error ${reply.status}`);
    } catch (error) {
      notify(error instanceof TypeError ? `${file.name} could not be handed to fttune (is it still running?).` : `${error.message}.`);
      return;
    }
    if (!window.location.hash.startsWith('#tables')) window.location.hash = '#tables';
    await refresh();
    resumeSend();                                         // the file was opened in order to send it: on with that
  });
}
