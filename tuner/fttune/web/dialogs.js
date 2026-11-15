// fttune, part of the page
// What lies over the page for a moment: the changes that are not saved, the preferences, and what an agent may do.

import { $, app, esc, fmt, post, prefs } from './core.js';
import { refresh } from './connection.js';
import { afterEdit, sendEdit, undoEdit } from './editing.js';
import { howFar, notify, paintMenu, saveTune } from './menu.js';

const sheet = { kind: null, sure: false };
const LEVELS = [['careful', 'Careful'], ['normal', 'Normal'], ['free', 'Free']];
const LEVEL_SAYS = { careful: '5 % (ignition 1°) a change, 25 % (5°) in all', normal: '15 % (ignition 3°) a change, 60 % (10°) in all', free: 'no limit' };

function show(kind, title, body, actions) {
  sheet.kind = kind;
  $('sheet-title').textContent = title;
  $('sheet-body').innerHTML = body;
  $('sheet-actions').innerHTML = actions;
  $('sheet').hidden = false;
}

export function closeSheet() {
  sheet.kind = null;
  sheet.sure = false;
  $('sheet').hidden = true;
}

/** Draw again what is open, after the app's state was fetched anew. */
export function repaintOpen() {
  if (sheet.kind === 'changes') paintChanges();
  if (sheet.kind === 'prefs') paintPrefs();
  if (!$('agent-panel').hidden) paintAgent();
}

// ---- the changes that are not saved ----------------------------------------------------------------

export function openChanges() {
  sheet.sure = false;
  paintChanges();
}

function paintChanges() {
  const edit = app.info ? app.info.edit : { changes: [], undo: 0 }, changes = edit.changes, live = Boolean(edit.live);
  const settings = changes.filter((change) => change.kind === 'setting');
  const tables = new Map();
  for (const change of changes.filter((one) => one.kind === 'cell')) {
    if (!tables.has(change.parameter)) tables.set(change.parameter, { what: change.what, cells: [] });
    tables.get(change.parameter).cells.push(change);
  }
  const shown = (value) => (typeof value === 'number' ? fmt(value, Number.isInteger(value) ? 0 : 3).replace(/\.?0+$/, '') : esc(String(value)));
  const said = (value) => ({ true: 'on', false: 'off' }[value] || value);
  let body = changes.length ? `<p class="sheet-lead">${live
    ? 'The engine runs on these already: they are in the ECU’s working memory. They are gone when the ignition is switched off, unless saved to the ECU.'
    : 'Made to the tune file that is open. They are in no file until it is saved.'}</p>` : '<p class="sheet-lead">Nothing is changed.</p>';
  if (settings.length) {
    body += `<h3>Settings</h3><div class="changes">${settings.map((change) =>
      `<div><span class="what" title="${esc(change.path)}">${esc(change.label || change.what)}</span><span class="was">${esc(said(change.before))}</span><span class="to">→</span><b>${esc(said(change.after))}</b></div>`).join('')}</div>`;
  }
  for (const [parameter, table] of tables) {
    const few = table.cells.slice(0, 8);
    const where = (cell) => (cell.row_value !== undefined ? `${shown(cell.row_value)} × ${shown(cell.column_value)}` : `row ${cell.row + 1}, column ${cell.column + 1}`);
    body += `<h3><a href="#tables/${parameter}" data-close>${esc(table.what)}</a><span class="quiet"> · ${table.cells.length} cell${table.cells.length === 1 ? '' : 's'}</span></h3>` +
      `<div class="changes">${few.map((cell) => `<div><span class="what">${where(cell)}</span><span class="was">${shown(cell.before)}</span><span class="to">→</span><b>${shown(cell.after)}</b></div>`).join('')}` +
      `${table.cells.length > few.length ? `<div><span class="what quiet">and ${table.cells.length - few.length} more</span></div>` : ''}</div>`;
  }
  const many = `${changes.length} change${changes.length === 1 ? '' : 's'}`;
  const back = live ? (sheet.sure ? `Put back ${many} on the ECU? Press again` : 'Put the ECU back as it was') : (sheet.sure ? `Discard ${many}? Press again` : 'Discard all');
  show('changes', changes.length ? `${many} not saved` : 'No changes', body,
    `<button class="ghost" data-do="close" type="button">Close</button>
     <button class="ghost" data-do="undo" type="button"${edit.undo ? '' : ' disabled'}>Undo last</button>
     <button class="ghost${sheet.sure ? ' sure' : ''}" data-do="back" type="button"${changes.length ? '' : ' disabled'}>${back}</button>
     <button class="primary" data-do="save" type="button"${changes.length ? '' : ' disabled'}>${live ? 'Save to ECU' : 'Save tune file…'}</button>`);
}

// ---- preferences -----------------------------------------------------------------------------------

const levels = (now, can = true) => `<span class="seg" role="group">${LEVELS.map(([level, label]) =>
  `<button type="button" data-level="${level}" aria-pressed="${level === now}"${can ? '' : ' disabled'} data-tip="${LEVEL_SAYS[level]}">${label}</button>`).join('')}</span>`;

const tick = (name, label, more) => `<label class="pref"><input type="checkbox" data-pref="${name}"${prefs()[name] ? ' checked' : ''}>` +
  `<span><b>${label}</b><small>${more}</small></span></label>`;

export function openPrefs() {
  paintPrefs();
}

function paintPrefs() {
  const chosen = prefs(), favourites = (chosen.favourites || []).length;
  show('prefs', 'Preferences',
    `<p class="sheet-lead">Kept by fttune on this computer, also over a restart.</p>
     <h3>What is off</h3>
     ${tick('show_off', 'List and find what is not in use', 'Tables and pages FT Manager would not show for the tune as it is are left out of the list and of the search. With this they are there, marked “off”.')}
     ${tick('edit_off', 'Change what is off', 'Let tables and settings that are not in use be changed all the same, by you or by an agent. It changes nothing the engine does until they are switched on.')}
     <h3>Agent</h3>
     ${tick('agent_at_start', 'An agent may change the tune whenever an ECU is connected', 'Without this it is off at every start and when the ECU comes back, until you switch it on.')}
     <div class="pref"><span><b>How far an agent moves a cell at a time</b><small>${LEVEL_SAYS[chosen.agent_level] || ''}. It never saves to the ECU.</small></span>${levels(chosen.agent_level)}</div>
     <h3>Live data</h3>
     <div class="pref"><span><b>${favourites} favourite value${favourites === 1 ? '' : 's'}</b><small>Starred on the live data page, and kept at its front.</small></span>` +
     `<button class="ghost" type="button" data-forget${favourites ? '' : ' disabled'}>Forget them</button></div>`,
    '<button class="primary" data-do="close" type="button">Done</button>');
}

export async function setPrefs(changes) {
  try {
    await post('/api/prefs', changes);
  } catch (error) {
    notify(/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
  }
  await refresh();
  await afterEdit();                                      // what is listed, and what can be changed, may be different now
}

// ---- what an agent may do --------------------------------------------------------------------------

function paintAgent() {
  const agent = app.info ? app.info.agent : null;
  if (!agent) { $('agent-panel').hidden = true; return; }
  const on = Boolean(agent.on), level = agent.limits.level || 'custom';
  $('agent-panel').innerHTML = `<h2>Agent</h2>
    <div class="pref"><span><b>An agent may change the ECU’s tune</b><small>Over MCP, in the ECU’s working memory only. Saving to the ECU stays with you.</small></span>` +
    `<button type="button" class="toggle${on ? ' on' : ''}" data-agent="${on ? 'off' : 'on'}" aria-pressed="${on}"${agent.can ? '' : ' disabled'} aria-label="An agent may change the ECU’s tune"${agent.can ? '' : ` data-tip="${esc(agent.why || '')}"`}><i></i></button></div>
    ${agent.can ? '' : `<p class="why">${esc(agent.why || '')}</p>`}
    <div class="pref"><span><b>How far it moves a cell at a time</b><small>${esc(howFar(agent.limits))}</small></span>${levels(level, agent.can)}</div>
    <label class="pref"><input type="checkbox" data-pref="agent_at_start"${prefs().agent_at_start ? ' checked' : ''}><span><b>Switch it on whenever an ECU is connected</b><small>Otherwise it is off at every start.</small></span></label>`;
}

export function openAgent(open = $('agent-panel').hidden) {
  $('agent-panel').hidden = !open;
  $('agent-on').setAttribute('aria-expanded', String(open));
  if (open) paintAgent();
}

async function allowAgent(on) {
  try {
    await post('/api/agent/allow', { on });
  } catch (error) {
    notify(/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
  }
  await refresh();
}

export function wireDialogs() {
  $('sheet').addEventListener('mousedown', (event) => { if (event.target === $('sheet')) closeSheet(); });
  $('sheet').addEventListener('click', async (event) => {
    if (event.target.closest('[data-close]')) { closeSheet(); return; }
    const level = event.target.closest('button[data-level]');
    if (level) { await setPrefs({ agent_level: level.dataset.level }); return; }
    if (event.target.closest('[data-forget]')) { await setPrefs({ favourites: [] }); return; }
    const button = event.target.closest('button[data-do]');
    if (!button || button.disabled) return;
    const what = button.dataset.do;
    if (what === 'close') closeSheet();
    else if (what === 'undo') { await undoEdit(); }
    else if (what === 'save') { closeSheet(); saveTune(); }
    else if (what === 'back') {
      if (!sheet.sure) { sheet.sure = true; paintChanges(); return; }     // everything would be gone: it asks once more, in place
      sheet.sure = false;
      if (await sendEdit('revert', {})) await afterEdit();
    }
  });
  $('sheet').addEventListener('change', (event) => {
    const box = event.target.closest('input[data-pref]');
    if (box) setPrefs({ [box.dataset.pref]: box.checked });
  });
  $('agent-panel').addEventListener('click', async (event) => {
    const flip = event.target.closest('button[data-agent]');
    if (flip && !flip.disabled) { await allowAgent(flip.dataset.agent === 'on'); return; }
    const level = event.target.closest('button[data-level]');
    if (level && !level.disabled) await setPrefs({ agent_level: level.dataset.level });
  });
  $('agent-panel').addEventListener('change', (event) => {
    const box = event.target.closest('input[data-pref]');
    if (box) setPrefs({ [box.dataset.pref]: box.checked });
  });
  document.addEventListener('mousedown', (event) => {
    if (!$('agent-panel').hidden && !event.target.closest('#agent-panel, #agent-on, #menu')) openAgent(false);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (!$('sheet').hidden) closeSheet();
    openAgent(false);
  });
  paintMenu();
}
