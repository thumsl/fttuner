// fttune, part of the page
// Changing a tune: choosing cells and the tools for them, settings, undo, and what is said about a change.

import { $, api, app, COMMAND, esc, fmt, MAC, withUnit } from './core.js';
import { t } from './i18n.js';
import { refresh } from './connection.js';
import { buildTableList, canChange, hideTooltip, showTable } from './tables.js';
import { showPage } from './pages.js';
import { pull, pullEnd, pullMove, pullStart } from './charts.js';
import { notify } from './menu.js';

/** Send one change to the tune file being browsed; says why if the tune will not take it. */
export async function sendEdit(what, body) {
  pick.said = null;
  try {
    return await api(`/api/edit/${what}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch (error) {
    say(/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
    return null;
  }
}

/** After a change: fetch what is true now and draw what is on screen again. */
export async function afterEdit() {
  await refresh();
  buildTableList();
  if (app.entry != null) await showPage(app.entry);              // a page, with the tables it draws
  else if (app.parameter != null) await showTable(app.parameter);
}

/** What the tools say when the tune cannot be changed at all (said when shown, in the page's language). */
export const readOnly = () => [t('Read-only'), t('open a tune file to make changes')];

/** The chosen cells of the table on screen, each as "row,column" of the table itself, whichever way it is drawn. */
export const pick = {
  cells: new Set(),
  anchor: null,                 // what a Shift-click reaches back to: the two ends of what was pressed before it
  cursor: null,                 // the cell an arrow key moves on from: the one pressed or moved to last, [row, column]
  drag: null,                   // while the mouse is held down: where it went down, and what was chosen before
  armed: null,                  // while a number is being typed: what Enter will do with it
  last: 'set',
  said: null,                   // something to tell about the last thing asked for, shown until the next
  busy: false,
};

export const drawnSwapped = () => Boolean(app.swapped && app.table && app.table.rows.length > 1);

export function dropPick() {
  pick.cells.clear();
  pick.anchor = pick.drag = pick.said = pick.cursor = null;
}

/** The two ends, as [row, column] of the table itself, of what a cell or a heading of the grid stands for. */
export function endsOf(node) {
  const lastRow = app.table.rows.length - 1, lastColumn = app.table.columns.length - 1, swapped = drawnSwapped();
  if (node.tagName === 'TD') {
    const r = Number(node.dataset.r), c = Number(node.dataset.c), cell = swapped ? [c, r] : [r, c];
    return [cell, cell];
  }
  if (node.dataset.r === undefined && node.dataset.c === undefined) return [[0, 0], [lastRow, lastColumn]];   // the corner: all of it
  const across = node.dataset.r !== undefined;                 // a heading of a line across the grid as it is drawn
  const index = Number(across ? node.dataset.r : node.dataset.c);
  return across !== swapped ? [[index, 0], [index, lastColumn]] : [[0, index], [lastRow, index]];
}

/** The cells of the block that holds both of two stretches. */
export function blockOver(a, b) {
  const rows = [a[0][0], a[1][0], b[0][0], b[1][0]], columns = [a[0][1], a[1][1], b[0][1], b[1][1]], keys = [];
  for (let row = Math.min(...rows); row <= Math.max(...rows); row += 1) {
    for (let column = Math.min(...columns); column <= Math.max(...columns); column += 1) keys.push(`${row},${column}`);
  }
  return keys;
}

/** The mouse goes down on the grid: choose what is under it, and go on choosing while it is dragged. */
export function pickPress(event) {
  if (event.button !== 0 || !app.table || event.target.closest('input')) return;
  const node = event.target.closest('td[data-r][data-c], th');
  if (!node) return;
  event.preventDefault();                                   // nothing gets marked as text while dragging
  $('grid').focus({ preventScroll: true });                 // a cell being typed in is finished, and the keys go to the table
  const ends = endsOf(node), adding = event.metaKey || event.ctrlKey, key = ends[0].join(',');
  if (adding && !event.shiftKey && node.tagName === 'TD' && pick.cells.has(key)) {
    pick.cells.delete(key);                                 // pressed again with Command or Ctrl: let go of it
    paintPick();
    return;
  }
  const from = event.shiftKey && pick.anchor ? pick.anchor : ends;
  pick.anchor = from;
  pick.cursor = ends[0];
  pick.drag = { from, kept: adding ? [...pick.cells] : [] };
  pick.cells = new Set([...pick.drag.kept, ...blockOver(from, ends)]);
  hideTooltip();
  paintPick();
}

export function pickDrag(event) {
  if (!pick.drag || !app.table) return;
  const under = document.elementFromPoint(event.clientX, event.clientY);
  const node = under && under.closest('#grid td[data-r][data-c], #grid th');
  if (!node) return;
  pick.cursor = endsOf(node)[0];
  const keys = new Set([...pick.drag.kept, ...blockOver(pick.drag.from, endsOf(node))]);
  if (keys.size === pick.cells.size && [...keys].every((key) => pick.cells.has(key))) return;
  pick.cells = keys;
  paintPick();
}

/** Show which cells are chosen, and what can be done to them. */
export function paintPick() {
  const swapped = drawnSwapped();
  for (const cell of $('grid').querySelectorAll('td[data-r]')) {
    cell.classList.toggle('sel', pick.cells.has(swapped ? `${cell.dataset.c},${cell.dataset.r}` : `${cell.dataset.r},${cell.dataset.c}`));
  }
  pick.said = null;
  paintTools();
}

/** What the chosen cells hold, in a few words: the parts of the line, the most telling first. */
export function pickSummary() {
  const table = app.table, shown = (value) => fmt(value, table.decimals);
  let count = 0, sum = 0, low = Infinity, high = -Infinity;
  for (const key of pick.cells) {
    const [row, column] = key.split(',').map(Number), value = table.cells[row][column];
    count += 1;
    sum += value;
    low = Math.min(low, value);
    high = Math.max(high, value);
  }
  if (count === 1) return [t('{count} cell', { count }), withUnit(shown(low), table.value_unit)];
  return [t('{count} cells', { count }), t('average {value}', { value: withUnit(shown(sum / count), table.value_unit) }),
    t('{low} to {high}', { low: shown(low), high: shown(high) })];
}

/** The tools over the grid: which of them can be used right now, and the line of words at their end. */
export function paintTools() {
  const info = app.info;
  if (!app.table || !info || $('cell-tools').hidden) return;
  const can = canChange(), any = pick.cells.size > 0, typing = document.activeElement === $('cells-number');
  for (const button of $('cell-tools').querySelectorAll('button')) {
    const what = button.dataset.do;
    button.disabled = what === 'undo' ? !(can && info.edit.undo > 0) : !(can && any);
    button.classList.toggle('armed', typing && pick.armed === what);
  }
  $('cells-number').disabled = !can;
  // one line of words; where there is no room for all of it, whole parts are left out from the end, not cut
  const hint = [...(info.edit.live ? [t('Live: each change goes to the ECU at once')] : []),
    t('Drag to choose cells'), t('Arrow keys move, with Shift they take a block'), t('Shift-click takes a block'),
    t('{command}-click adds or drops a cell', { command: COMMAND })];
  const off = info.edit.can && !can;                        // the tune can be changed, this table is not in use
  const parts = any ? pickSummary() : can ? hint : off ? [t('Not in use in this tune'), t('shown, not changed')] : readOnly();
  const line = $('cells-picked');
  line.innerHTML = parts.map((part) => `<span>${esc(part)}</span>`).join('');
  line.title = parts.join(' · ') + (can || off ? '' : ` · ${info.edit.why}`);
  line.classList.toggle('live', Boolean(can && info.edit.live && !any));
  $('cells-said').textContent = pick.said || '';
  $('cells-said').hidden = !pick.said;
}

/** Tell something about a change that was asked for: over the grid if its tools are on screen, else under the top bar. */
export function say(message) {
  if (!$('cell-tools').hidden) {
    pick.said = message;
    paintTools();
    clearTimeout(pick.saidTimer);
    pick.saidTimer = setTimeout(() => { if (pick.said === message) { pick.said = null; paintTools(); } }, 8000);
    return;
  }
  notify(message);
}

/** Do one thing to the chosen cells, then show what the table holds now. */
export async function changePicked(operation, more = {}) {
  if (!app.table || pick.busy) return;
  if (!app.info.edit.can) { say(app.info.edit.why); return; }
  if (!canChange()) { say(t('This table is not in use in this tune, so it is not changed from here. The preferences can allow it.')); return; }
  if (!pick.cells.size) { say(t('Choose the cells first: drag over them.')); return; }
  pick.busy = true;
  try {
    const cells = [...pick.cells].map((key) => key.split(',').map(Number));
    if (await sendEdit('apply', { parameter: app.table.parameter, cells, operation, ...more })) await afterEdit();
  } finally {
    pick.busy = false;
  }
}

/** Interpolate the chosen cells: 'both' ways over the region, or 'down' or 'across' as the grid is drawn. */
export function interpolatePicked(way) {
  return changePicked('interpolate', { along: way === 'both' ? 'both' : (way === 'down') !== drawnSwapped() ? 'rows' : 'columns' });
}

/** The number typed for set, add, subtract and multiply: null if none is typed, undefined (having said why) if it is not one. */
export function typedNumber() {
  const text = $('cells-number').value.trim();
  if (text === '') return null;
  if (/^[-+−]?(\d+\.?\d*|\.\d+)$/.test(text)) return Number(text.replace('−', '-'));
  say(t('“{text}” is not a number fttune can read. Write it with a decimal point, like 1.05.', { text }));
  return undefined;
}

/** Have the number typed for one of set, add, subtract and multiply; Enter then carries it out. */
export function armNumber(operation) {
  if (!canChange()) { say(app.info.edit.can ? t('This table is not in use in this tune, so it is not changed from here.') : app.info.edit.why); return; }
  pick.armed = operation;
  const box = $('cells-number');
  box.focus();
  box.select();
  paintTools();
}

/** Set, add, subtract or multiply with the number that is typed; with none typed yet, ask for it. */
export function numberPicked(operation) {
  const number = typedNumber();
  if (number == null) { armNumber(operation); return; }
  pick.last = operation;
  changePicked(operation, { value: number });
}

/** Take the latest change back, whatever it was. */
export async function undoEdit() {
  if (!app.info || !app.info.edit.can || pick.busy) return;
  pick.busy = true;
  try {
    const answer = await sendEdit('undo', {});
    if (!answer) return;
    if (!answer.undone) { say(t('There is nothing to take back.')); return; }
    await afterEdit();
    const undone = answer.undone;
    const inSight = undone.kind === 'cells' && app.table && undone.parameter === app.table.parameter && !$('cell-tools').hidden;
    if (!inSight) {
      const values = { count: undone.cells, what: undone.what };
      say(undone.kind !== 'cells' ? t('Took back the change to {what}.', values)
        : undone.cells === 1 ? t('Took back the change to {count} cell of {what}.', values) : t('Took back the change to {count} cells of {what}.', values));
    }
  } finally {
    pick.busy = false;
  }
}

export const PICK_KEYS = {
  i: () => interpolatePicked('both'), v: () => interpolatePicked('down'), h: () => interpolatePicked('across'),
  s: () => changePicked('smooth'),
  '=': () => armNumber('set'), '+': () => armNumber('add'), '-': () => armNumber('subtract'), '*': () => armNumber('multiply'),
};

// a step of each arrow key over the grid as it is drawn: [rows down, columns right]
const ARROWS = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };

/** Move the chosen cell a step over the grid as it is drawn; ``wider`` (Shift): the block from where it began to
 *  the cell moved to. With nothing chosen, the grid's first cell is. The cell stays in sight where the page scrolls. */
function stepPick([down, right], wider) {
  const table = app.table, swapped = drawnSwapped();
  const [rows, columns] = swapped ? [right, down] : [down, right];          // the step in the table's own rows and columns
  let at = pick.cursor && pick.cells.size ? pick.cursor : null;
  if (!at && pick.cells.size) at = [...pick.cells].map((key) => key.split(',').map(Number)).sort((a, b) => a[0] - b[0] || a[1] - b[1])[0];
  const next = !at ? [0, 0] : [Math.max(0, Math.min(table.rows.length - 1, at[0] + rows)), Math.max(0, Math.min(table.columns.length - 1, at[1] + columns))];
  pick.cursor = next;
  if (wider && at && pick.anchor) pick.cells = new Set(blockOver(pick.anchor, [next, next]));
  else {
    pick.anchor = [next, next];
    pick.cells = new Set([next.join(',')]);
  }
  hideTooltip();
  paintPick();
  const [r, c] = swapped ? [next[1], next[0]] : next;
  const cell = $('grid').querySelector(`td[data-r="${r}"][data-c="${c}"]`);
  if (cell) cell.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

/** The keys of the table: one for each of its tools, Escape to let go of the cells, and undo. */
export function pickKeys(event) {
  if (app.view !== 'tables' || !app.info || !$('spot').hidden) return;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;       // typing: the keys are letters there
  const command = event.metaKey || event.ctrlKey;
  if (command && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'z') {
    if (!app.info.edit.can) return;
    event.preventDefault();
    if (!event.repeat) undoEdit();
    return;
  }
  if (command && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'a') {
    if (!app.table || $('cell-tools').hidden) return;       // no grid on screen: the browser's own "select all"
    event.preventDefault();
    const all = [[0, 0], [app.table.rows.length - 1, app.table.columns.length - 1]];
    pick.anchor = all;
    pick.cells = new Set(blockOver(all, all));
    paintPick();
    return;
  }
  if (command || event.altKey || !app.table || $('cell-tools').hidden) return;
  if (event.key === 'Escape') {
    if (pick.cells.size) { dropPick(); paintPick(); }
    return;
  }
  const step = ARROWS[event.key];
  if (step) {
    // not in the list of tables, which the arrows go through; not behind something laid over the page; and on a page
    // of settings, until a cell is chosen, the arrows scroll the page
    const where = event.target instanceof Element ? event.target : null;
    if ((where && where.closest('.sidebar')) || !$('sheet').hidden || !$('picker').hidden || !$('grid').querySelector('td') ||
        (app.entry != null && !pick.cells.size)) return;
    event.preventDefault();
    stepPick(step, event.shiftKey);
    return;
  }
  const act = PICK_KEYS[event.key.length === 1 ? event.key.toLowerCase() : event.key];
  if (!act || !pick.cells.size) return;
  event.preventDefault();
  if (!event.repeat) act();                                  // a key held down does it once, not over and over
}

export function wirePick() {
  $('curve').addEventListener('mousedown', pullStart);
  window.addEventListener('mousemove', pullMove);
  window.addEventListener('mouseup', () => pullEnd(true));
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && pull.at) { event.stopPropagation(); pullEnd(false); } }, true);
  $('undo-key').textContent = MAC ? '⌘Z' : 'Ctrl+Z';
  $('grid').addEventListener('mousedown', pickPress);
  window.addEventListener('mousemove', pickDrag);
  window.addEventListener('mouseup', () => { pick.drag = null; });
  // Ctrl-click chooses a cell; on a Mac it would open the menu as well
  $('grid').addEventListener('contextmenu', (event) => { if (event.ctrlKey) event.preventDefault(); });
  document.addEventListener('keydown', pickKeys);
  $('cell-tools').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-do]');
    if (!button || button.disabled) return;
    const what = button.dataset.do;
    if (what === 'interpolate') interpolatePicked(button.dataset.way);
    else if (what === 'smooth') changePicked('smooth');
    else if (what === 'undo') undoEdit();
    else numberPicked(what);
  });
  const box = $('cells-number');
  box.addEventListener('focus', () => { if (!pick.armed) pick.armed = pick.last; paintTools(); });
  box.addEventListener('blur', () => { pick.armed = null; paintTools(); });
  box.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();                               // the page's own Enter and Escape are not meant
    const operation = pick.armed || pick.last, number = event.key === 'Enter' ? typedNumber() : null;
    if (event.key === 'Enter' && number === null) { say(t('Type the number first.')); return; }
    if (number === undefined) return;                      // not a number: it was said, and the box is there to mend it
    $('grid').focus({ preventScroll: true });              // back to the table, whose keys work again
    if (event.key === 'Enter') { pick.last = operation; changePicked(operation, { value: number }); }
  });
}

// ---- the menu beside the name, what the page has to tell, and showing that it is busy -----------------
