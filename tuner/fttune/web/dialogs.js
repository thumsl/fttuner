// fttune, part of the page
// What lies over the page for a moment: the changes that are not saved, the preferences, and what an agent may do.

import { $, api, app, decimalsNeeded, esc, fmt, post, prefs, withUnit } from './core.js';
import { LANGUAGES, systemLanguage, t } from './i18n.js';
import { refresh } from './connection.js';
import { afterEdit, sendEdit, undoEdit } from './editing.js';
import { howFar, notify, paintMenu, saveTune } from './menu.js';
import { KINDS, unitSaid } from './units.js';

const sheet = { kind: null, sure: false };
// (said when shown, so that they are in the page's language)
const LEVELS = () => [['careful', t('Careful')], ['normal', t('Normal')], ['free', t('Free')]];
const says = (step, degrees, total, degreesTotal) => t('{step} % (ignition {degrees}°) a change, {total} % ({degrees_total}°) in all',
  { step, degrees, total, degrees_total: degreesTotal });
const LEVEL_SAYS = { get careful() { return says(5, 1, 25, 5); }, get normal() { return says(15, 3, 60, 10); }, get free() { return t('no limit'); } };

/** Open the sheet with this content; ``kind`` names what it holds (see ``sheetKind``). */
export function showSheet(kind, title, body, actions) {
  sheet.kind = kind;
  $('sheet').dataset.kind = kind;                          // (a sheet may be laid out its own way: see the style sheet)
  $('sheet-title').textContent = title;
  $('sheet-body').innerHTML = body;
  $('sheet-actions').innerHTML = actions;
  $('sheet').hidden = false;
}

/** What the sheet holds while it is open ("changes", "prefs", "autotune"), else null. */
export const sheetKind = () => sheet.kind;

export function closeSheet() {
  sheet.kind = null;
  sheet.sure = false;
  $('sheet').hidden = true;
}

/** Draw again what is open, after the app's state was fetched anew. */
export function repaintOpen() {
  describeChanged();                                      // (so that the list of changes has its units when it is opened)
  if (sheet.kind === 'changes') paintChanges();
  if (sheet.kind === 'prefs') paintPrefs();
  if (sheet.kind === 'units') paintUnits();
  if (!$('agent-panel').hidden) paintAgent();
}

// ---- the changes that are not saved ----------------------------------------------------------------

// The tables that hold changes, as the app describes them (/api/table): the list says where a changed cell is and
// what it holds in its table's own units. Each is asked for once, when the app's state first tells of a change to it.
const described = { of: null, tables: new Map() };        // parameter -> the table; null while it is asked for, false if it could not be read

function describeChanged() {
  const of = app.signature;
  if (described.of !== of) { described.of = of; described.tables.clear(); }       // another ECU or tune file: other tables
  for (const change of app.info ? app.info.edit.changes : []) {
    if (change.kind !== 'cell' || described.tables.has(change.parameter)) continue;
    described.tables.set(change.parameter, null);
    api(`/api/table?parameter=${change.parameter}`).catch(() => null).then((table) => {
      if (described.of !== of) return;
      described.tables.set(change.parameter, table || false);
      if (table && sheet.kind === 'changes') paintChanges();
    });
  }
}

/** Where a changed cell is, as its table's headings write it: "6,000 rpm @ 0.6 bar". A curve has only its columns. */
function placeOf(cell, table) {
  if (cell.row_value === undefined) return t('row {row}, column {column}', { row: cell.row + 1, column: cell.column + 1 });
  if (!table) return `${fmt(cell.row_value, decimalsNeeded([cell.row_value]))} @ ${fmt(cell.column_value, decimalsNeeded([cell.column_value]))}`;
  const column = withUnit(fmt(cell.column_value, decimalsNeeded(table.columns)), table.column_unit);
  return table.rows.length > 1 ? `${withUnit(fmt(cell.row_value, decimalsNeeded(table.rows)), table.row_unit)} @ ${column}` : column;
}

export function openChanges() {
  sheet.sure = false;
  for (const [parameter, table] of described.tables) if (table === false) described.tables.delete(parameter);       // asked for once more
  describeChanged();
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
  const said = (value) => ({ true: t('on'), false: t('off') }[value] || value);
  let body = changes.length ? `<p class="sheet-lead">${live
    ? t('The engine runs on these already: they are in the ECU’s working memory. They are gone when the ignition is switched off, unless saved to the ECU.')
    : t('Made to the tune file that is open. They are in no file until it is saved.')}</p>` : `<p class="sheet-lead">${t('Nothing is changed.')}</p>`;
  if (settings.length) {
    body += `<h3>${t('Settings')}</h3><div class="changes">${settings.map((change) =>
      `<div><span class="what" title="${esc(change.path)}">${esc(change.label || change.what)}</span><span class="was">${esc(said(change.before))}</span><span class="to">→</span><b>${esc(said(change.after))}</b></div>`).join('')}</div>`;
  }
  for (const [parameter, table] of tables) {
    const few = table.cells.slice(0, 8), known = described.tables.get(parameter) || null;
    // the cells as the table writes them: its decimals (more where a change would not show), the unit after the new value
    const decimals = Math.max(known ? known.decimals : 0, decimalsNeeded(few.flatMap((cell) => [cell.before, cell.after])));
    const shown = (value) => (typeof value === 'number' ? fmt(value, decimals) : String(value));
    const cells = table.cells.length;
    body += `<h3><a href="#tables/${parameter}" data-close>${esc(table.what)}</a><span class="quiet"> · ${cells === 1 ? t('{count} cell', { count: cells }) : t('{count} cells', { count: cells })}</span></h3>` +
      `<div class="changes">${few.map((cell) => `<div><span class="what">${esc(placeOf(cell, known))}</span><span class="was">${esc(shown(cell.before))}</span><span class="to">→</span><b>${esc(withUnit(shown(cell.after), known ? known.value_unit : ''))}</b></div>`).join('')}` +
      `${cells > few.length ? `<div><span class="what quiet">${t('and {count} more', { count: cells - few.length })}</span></div>` : ''}</div>`;
  }
  const count = changes.length;
  const back = live
    ? (sheet.sure ? (count === 1 ? t('Put back {count} change on the ECU? Press again', { count }) : t('Put back {count} changes on the ECU? Press again', { count })) : t('Put the ECU back as it was'))
    : (sheet.sure ? (count === 1 ? t('Discard {count} change? Press again', { count }) : t('Discard {count} changes? Press again', { count })) : t('Discard all'));
  showSheet('changes', !count ? t('No changes') : count === 1 ? t('{count} change not saved', { count }) : t('{count} changes not saved', { count }), body,
    `<button class="ghost" data-do="close" type="button">${t('Close')}</button>
     <button class="ghost" data-do="undo" type="button"${edit.undo ? '' : ' disabled'}>${t('Undo last')}</button>
     <button class="ghost${sheet.sure ? ' sure' : ''}" data-do="back" type="button"${count ? '' : ' disabled'}>${back}</button>
     <button class="primary" data-do="save" type="button"${count ? '' : ' disabled'}>${live ? t('Save to ECU') : t('Save tune file…')}</button>`);
}

// ---- preferences -----------------------------------------------------------------------------------

const levels = (now, can = true) => `<span class="seg" role="group">${LEVELS().map(([level, label]) =>
  `<button type="button" data-level="${level}" aria-pressed="${level === now}"${can ? '' : ' disabled'} data-tip="${LEVEL_SAYS[level]}">${label}</button>`).join('')}</span>`;

// the language of the page: the system's, or one of the three; each is named in its own language
const languages = (now) => `<span class="seg" role="group">${[['auto', t('System')], ...LANGUAGES].map(([code, label]) =>
  `<button type="button" data-language="${code}" aria-pressed="${code === now}">${esc(label)}</button>`).join('')}</span>`;

const tick = (name, label, more) => `<label class="pref"><input type="checkbox" data-pref="${name}"${prefs()[name] ? ' checked' : ''}>` +
  `<span><b>${label}</b><small>${more}</small></span></label>`;

export function openPrefs() {
  paintPrefs();
}

function paintPrefs() {
  const chosen = prefs(), favourites = (chosen.favourites || []).length;
  showSheet('prefs', t('Preferences'),
    `<p class="sheet-lead">${t('Kept by fttune on this computer, also over a restart.')}</p>
     <h3>${t('Language')}</h3>
     <div class="pref"><span><b>${t('Language of the page')}</b><small>${esc(t('System is the language this computer is set to: {language}. FT Manager’s own names and help text come in the same language.', { language: (LANGUAGES.find(([code]) => code === systemLanguage()) || LANGUAGES[0])[1] }))}</small></span>${languages(chosen.language || 'auto')}</div>
     <h3>${t('What is off')}</h3>
     ${tick('show_off', t('List and find what is not in use'), t('Tables and pages FT Manager would not show for the tune as it is are left out of the list and of the search. With this they are there, marked “off”.'))}
     ${tick('edit_off', t('Change what is off'), t('Let tables and settings that are not in use be changed all the same, by you or by an agent. It changes nothing the engine does until they are switched on.'))}
     <h3>${t('Agent')}</h3>
     ${tick('agent_at_start', t('An agent may change the tune whenever an ECU is connected'), t('Without this it is off at every start and when the ECU comes back, until you switch it on.'))}
     <div class="pref"><span><b>${t('How far an agent moves a cell at a time')}</b><small>${t('{limits}. It never saves to the ECU.', { limits: LEVEL_SAYS[chosen.agent_level] || '' })}</small></span>${levels(chosen.agent_level)}</div>
     <h3>${t('Live data')}</h3>
     <div class="pref"><span><b>${favourites === 1 ? t('{count} favourite value', { count: favourites }) : t('{count} favourite values', { count: favourites })}</b><small>${t('Starred on the live data page, and kept at its front.')}</small></span>` +
     `<button class="ghost" type="button" data-forget${favourites ? '' : ' disabled'}>${t('Forget them')}</button></div>`,
    `<button class="primary" data-do="close" type="button">${t('Done')}</button>`);
}

// ---- units ---------------------------------------------------------------------------------------------

// each kind of value a person may see in other units (units.js), as FT Manager offers them for the ECU's own screen
const UNIT_KINDS = () => [['pressure', t('Pressure')], ['temperature', t('Temperature')], ['speed', t('Speed')], ['lambda', t('Lambda')],
  ['power', t('Power')], ['torque', t('Torque')], ['fuel_flow', t('Fuel flow')], ['air_flow', t('Air flow')]];

export function openUnits() {
  paintUnits();
}

/** The units values are shown in, a kind on each line with one list, every list of one width: first what the ECU's own
 *  screen shows (its tune's measurement units), then each unit FT Manager offers for it. */
function paintUnits() {
  const chosen = prefs().units || {}, display = app.info && app.info.display, known = Boolean(display && display.ecu);
  const rows = UNIT_KINDS().map(([kind, name]) => {
    const now = chosen[kind] || 'ecu', ecu = known ? display.ecu[kind] : null;
    const options = [['ecu', ecu ? t('Same as the ECU ({unit})', { unit: unitSaid(ecu) }) : t('Same as the ECU')],
      ...Object.keys(KINDS[kind].units).map((unit) => [unit, unitSaid(unit)])];
    return `<label class="unit-row"><span>${esc(name)}</span><select data-units="${kind}">${options.map(([value, said]) =>
      `<option value="${esc(value)}"${value === now ? ' selected' : ''}>${esc(said)}</option>`).join('')}</select></label>`;
  }).join('');
  showSheet('units', t('Units'),
    `<p class="sheet-lead">${t('The live data, the logs, the top row and the dash show values in these. Tables and settings stay in the ECU’s own units.')}</p>` +
    `<div class="unit-rows">${rows}</div>` +
    `<p class="why">${known ? t('“Same as the ECU” is what its own screen shows, as its tune sets it. A log shows what the tune it holds sets.')
      : t('No ECU is connected: until its settings are read, “Same as the ECU” shows values as the ECU keeps them. A log shows what the tune it holds sets.')}</p>`,
    `<button class="primary" data-do="close" type="button">${t('Done')}</button>`);
}

const setUnit = (kind, value) => setPrefs({ units: { ...(prefs().units || {}), [kind]: value } });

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
  $('agent-panel').innerHTML = `<h2>${t('Agent')}</h2>
    <div class="pref"><span><b>${t('An agent may change the ECU’s tune')}</b><small>${t('Over MCP, in the ECU’s working memory only. Saving to the ECU stays with you.')}</small></span>` +
    `<button type="button" class="toggle${on ? ' on' : ''}" data-agent="${on ? 'off' : 'on'}" aria-pressed="${on}"${agent.can ? '' : ' disabled'} aria-label="${t('An agent may change the ECU’s tune')}"${agent.can ? '' : ` data-tip="${esc(agent.why || '')}"`}><i></i></button></div>
    ${agent.can ? '' : `<p class="why">${esc(agent.why || '')}</p>`}
    <div class="pref"><span><b>${t('How far it moves a cell at a time')}</b><small>${esc(howFar(agent.limits))}</small></span>${levels(level, agent.can)}</div>
    <label class="pref"><input type="checkbox" data-pref="agent_at_start"${prefs().agent_at_start ? ' checked' : ''}><span><b>${t('Switch it on whenever an ECU is connected')}</b><small>${t('Otherwise it is off at every start.')}</small></span></label>`;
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
    const language = event.target.closest('button[data-language]');
    if (language) {                                       // every text of the page changes: it is loaded again in the new language
      try { await post('/api/prefs', { language: language.dataset.language }); } catch (error) { notify(error.message); return; }
      window.location.reload();
      return;
    }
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
    const box = event.target.closest('input[data-pref]'), list = event.target.closest('select[data-units]');
    if (box) setPrefs({ [box.dataset.pref]: box.checked });
    if (list) setUnit(list.dataset.units, list.value);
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
