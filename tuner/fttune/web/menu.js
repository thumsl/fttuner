// fttune, part of the page
// The menu beside the name, the note under the top bar, the busy line, and opening a tune file.

import { $, api, app, MAC } from './core.js';
import { refresh } from './connection.js';
import { afterEdit, sendEdit, undoEdit } from './editing.js';
import { addLogFiles } from './logs.js';
import { openSend, resumeSend } from './sending.js';

// sure: "Discard all changes" was pressed once and asks to be pressed again; agent: the same for letting an agent change tables;
// saving: the changes are being written to the unit's flash right now
export const menu = { sure: false, agent: false, saving: false };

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
  // live: what is on show is the unit's own tune, and a change goes to the unit as it is made. Then there is no
  // file to save or check; the changes are saved to the unit (its flash), or the unit is put back.
  const live = Boolean(edit.live);
  const usable = { 'open-tune': true, 'open-log': true, save: some && !live, check: some && !live, keep: some && live,
    undo: edit.can && edit.undo > 0, discard: some, 'close-tune': Boolean(info && info.viewing), send: Boolean(info && info.send) };
  for (const entry of $('menu-list').querySelectorAll('[data-act]')) {
    entry.disabled = !usable[entry.dataset.act];
    if (entry.dataset.act === 'close-tune') entry.hidden = !usable['close-tune'];
    if (entry.dataset.act === 'save' || entry.dataset.act === 'check') entry.hidden = live;
    if (entry.dataset.act === 'keep') entry.hidden = !live;
    if (entry.dataset.act === 'send' && usable.send) {
      // always there: when a tune cannot be sent yet, choosing it says what is missing
      entry.textContent = info.viewing ? 'Send this tune to the unit…' : 'Send a tune to the unit…';
      entry.title = info.send.can ? 'Into a map slot that is not in use; checked by reading it back'
        : info.send.rehearse ? 'Writing to this unit is locked; a sending can be rehearsed, which only reads' : info.send.why || '';
    }
    if (entry.dataset.act === 'agent') {
      // an agent (over MCP) changes nothing of the unit's tune until this is switched on; it is off at every start
      const agent = info ? info.agent : null, on = Boolean(agent && agent.on), limits = agent ? agent.limits : null;
      entry.hidden = !agent || !info.connected;
      entry.disabled = !agent || !agent.can;
      entry.setAttribute('aria-checked', String(on));
      entry.classList.toggle('sure', menu.agent && !on);
      entry.textContent = on ? '✓ An agent may change tables: switch off'
        : menu.agent ? 'An agent will change what the engine runs on. Press again' : 'Let an agent change tables…';
      entry.title = !agent ? '' : !agent.can ? agent.why || ''
        : `${agent.tables ? `${agent.tables.length} table${agent.tables.length === 1 ? '' : 's'}` : 'Any table'}; ${howFar(limits)}; in the unit’s working memory only`;
    }
    if (entry.dataset.act === 'agent-level') {
      // how far an agent may move a cell: three levels, one click to the next
      const agent = info ? info.agent : null;
      entry.hidden = !agent || !info.connected;
      entry.disabled = !agent || !agent.can;
      if (agent) {
        const level = agent.limits.level || 'custom';
        entry.textContent = `Agent limits: ${level[0].toUpperCase()}${level.slice(1)} · ${howFar(agent.limits, true)}`;
        entry.title = 'Careful: 5 % (1°) a change. Normal: 15 % (3°). Free: no limit. Click for the next level';
      }
    }
    if (entry.dataset.act === 'discard') {
      entry.classList.toggle('sure', menu.sure && some);
      const many = `${changes} change${changes === 1 ? '' : 's'}`;
      entry.textContent = live ? (menu.sure && some ? `Put back ${many} on the unit? Press again` : 'Put the unit back as it was')
        : menu.sure && some ? `Discard ${many}? Press again` : 'Discard all changes';
    }
  }
  $('unsaved').hidden = changes === 0;
  $('unsaved').classList.toggle('live', live);
  // the count stays whatever the width; the words go when the window is narrow (see .roomy in the style sheet)
  $('unsaved').innerHTML = `${changes}<span class="roomy">${live ? ` change${changes === 1 ? '' : 's'} not saved` : ` unsaved change${changes === 1 ? '' : 's'}`}</span>`;
  $('unsaved').setAttribute('aria-label', live ? `${changes} change${changes === 1 ? '' : 's'} not saved` : `${changes} unsaved change${changes === 1 ? '' : 's'}`);
  $('unsaved').title = live ? 'The engine runs on them already, from the unit’s working memory: gone when the ignition is switched off, unless saved. Open the menu to undo them or put the unit back'
    : 'Open the menu to save, check or discard them';
  // saving them to the unit: one press, and always in the same place while the unit's tune can be changed
  const save = $('save-unit');
  save.hidden = !live;
  save.disabled = !some || menu.saving;
  save.title = some ? `Write the ${changes === 1 ? 'change' : `${changes} changes`} into the unit’s flash, so that ${changes === 1 ? 'it outlasts' : 'they outlast'} the ignition (${MAC ? '⌘S' : 'Ctrl+S'})`
    : 'No changes to save';
  $('agent-on').hidden = !(info && info.agent && info.agent.on);
}

/** How far an agent may move a cell, in words. */
function howFar(limits, short = false) {
  if (limits.free) return short ? 'no limit' : 'no limit on how far a cell is moved';
  return short ? `${limits.step} % / ${limits.degrees}° a change`
    : `a cell by ${limits.step} % (ignition ${limits.degrees}°) at a time, ${limits.total} % (${limits.degrees_total}°) in all`;
}

/** Take the agent's limits to the next level: careful, normal, free. */
async function nextAgentLevel() {
  const levels = ['careful', 'normal', 'free'], now = app.info && app.info.agent ? app.info.agent.limits.level : 'normal';
  const level = levels[(levels.indexOf(now) + 1) % levels.length];
  try {
    await api('/api/agent/limits', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ level }) });
  } catch (error) {
    notify(/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
  }
  await refresh();
  openMenu(true);                                           // the menu stays open: it shows the level it is at now
}

/** Let an agent change the unit's tables, or stop it. */
async function allowAgent(on) {
  try {
    await api('/api/agent/allow', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on }) });
  } catch (error) {
    notify(/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
  }
  await refresh();
}

/** Save the changes made to the unit's tune: write them into its flash. */
async function saveToUnit() {
  if (menu.saving) return;
  if (!app.info || !app.info.edit.live || !app.info.edit.changes.length) { notify('There are no changes to save.'); return; }
  menu.saving = true;
  paintMenu();
  try {
    const answer = await busyWith('Saving to the unit\u2026', () => sendEdit('keep', {}));
    const said = answer ? null : $('cells-said').textContent || 'The changes could not be saved to the unit.';
    await afterEdit();                                      // what is saved and what is not, as the unit has it now
    if (said) { notify(said); return; }
    const done = answer.kept_on_unit.length ? `Saved to the unit: ${answer.kept_on_unit.join(', ')}.` : 'There was nothing to save.';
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
  menu.sure = menu.agent = false;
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
  const agentOn = Boolean(app.info && app.info.agent && app.info.agent.on);
  if (what === 'agent' && !agentOn && !menu.agent) {       // it will change what the engine runs on: it asks once more too
    menu.agent = true;
    paintMenu();
    return;
  }
  openMenu(false);
  if (what === 'open-tune') $('tune-file').click();
  else if (what === 'open-log') $('log-file').click();
  else if (what === 'save') saveTune();
  else if (what === 'keep') await saveToUnit();
  else if (what === 'agent') await allowAgent(!agentOn);
  else if (what === 'agent-level') await nextAgentLevel();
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
  for (const key of document.querySelectorAll('kbd[data-keys]')) key.textContent = MAC ? `⌘${key.dataset.keys}` : `Ctrl+${key.dataset.keys}`;
  $('menu-open').addEventListener('click', () => openMenu($('menu-list').hidden));
  $('unsaved').addEventListener('click', () => openMenu(true));
  $('agent-on').addEventListener('click', () => allowAgent(false));       // one click stops it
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
    if (!$('menu-list').hidden && !event.target.closest('#menu, #unsaved')) openMenu(false);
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
