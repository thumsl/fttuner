// fttune, part of the page
// What sets the tune on show apart from the ECU's own, and writing what a person chose of it: the tune kept while the
// ECU was away, laid out by itself when the ECU is back, and a tune file that is open, when it is asked for.

import { $, api, app, decimalsNeeded, esc, fmt, post, withUnit } from './core.js';
import { t } from './i18n.js';
import { afterEdit } from './editing.js';
import { closeSheet, sheetKind, showSheet } from './dialogs.js';
import { busyWith, notify } from './menu.js';

// found: what the app said sets them apart; ticked: the items to write; sure: "Take the ECU's tune" was pressed once;
// said: what came of the last write, where some of it was not taken
const sheet = { found: null, ticked: new Set(), sure: false, said: null, busy: false };

// (said when shown, so that they are in the page's language)
const GROUPS = () => ({
  mine: [t('Changed here while it was away'), ''],
  lost: [t('Lost by the ECU'), t('It held them in its working memory, and they were not saved before its ignition went off.')],
  theirs: [t('Changed on the ECU meanwhile'), t('They stay as the ECU has them unless ticked: ticked, what it held before is written back.')],
  differs: [t('Differs from the ECU'), ''],
});

const said = (value) => ({ true: t('on'), false: t('off') }[value] || String(value));
const placesOf = (item) => (item.kind === 'table' ? item.cells.length : 1);
const ending = (text) => (/[.!?]$/.test(text) ? text : `${text}.`);

/** The stretch of an axis some cells lie on, as the table's headings write it: "2,000–3,500 rpm". */
function stretch(values, unit) {
  const low = Math.min(...values), high = Math.max(...values), decimals = decimalsNeeded(values);
  if (low === high) return withUnit(fmt(low, decimals), unit);
  return withUnit(low < 0 ? t('{low} to {high}', { low: fmt(low, decimals), high: fmt(high, decimals) }) : `${fmt(low, decimals)}–${fmt(high, decimals)}`, unit);
}

function whereOf(item) {
  const columns = stretch(item.cells.map((cell) => cell.column_value), item.column_unit);
  return item.one_row ? columns : `${stretch(item.cells.map((cell) => cell.row_value), item.row_unit)} @ ${columns}`;
}

/** One difference, with its tick. What is shown going where: for what would be written, from what the ECU holds to
 *  what it would hold; for what the ECU changed itself, from what it held to what it holds. */
function row(item, group) {
  const back = group === 'theirs';
  let facts;
  if (item.kind === 'table') {
    const count = item.cells.length, one = count === 1 ? item.cells[0] : null;
    const decimals = Math.max(item.decimals, decimalsNeeded(item.cells.slice(0, 8).flatMap((cell) => [cell.yours, cell.ecu])));
    const change = one ? `<span class="was">${esc(fmt(back ? one.was : one.ecu, decimals))}</span><span class="to">→</span>` +
      `<b>${esc(withUnit(fmt(back ? one.ecu : one.yours, decimals), item.value_unit))}</b>` : '';
    facts = `<span class="where">${count === 1 ? '' : `${t('{count} cells', { count })} · `}${esc(whereOf(item))}</span>${change}`;
  } else {
    facts = `<span class="was">${esc(said(back ? item.was : item.ecu))}</span><span class="to">→</span><b>${esc(said(back ? item.ecu : item.yours))}</b>`;
  }
  const name = item.kind === 'table' ? item.title : item.label || item.what;
  return `<label class="diff-item"><input type="checkbox" data-item="${esc(item.id)}"${sheet.ticked.has(item.id) ? ' checked' : ''}>` +
    `<span class="what"${item.kind === 'setting' ? ` title="${esc(item.path)}"` : ''}>${esc(name)}</span>${facts}</label>`;
}

function paint() {
  const found = sheet.found, copy = found.of === 'copy', names = GROUPS();
  const groups = found.groups.filter((group) => group.items.length);
  let body = `<p class="sheet-lead">${copy
    ? `<b>${esc(found.unit.product)}</b> · ${t('map {slot}', { slot: found.slot + 1 })} · ${!found.places ? t('Your tune and the ECU’s are the same.')
      : found.places === 1 ? t('Your tune differs from the ECU’s in {count} place.', { count: 1 }) : t('Your tune differs from the ECU’s in {count} places.', { count: found.places })}`
    : `<b>${esc(found.file || '')}</b> · ${!found.places ? t('This file and the ECU’s tune are the same.')
      : found.places === 1 ? t('This file differs from the ECU’s tune in {count} place.', { count: 1 }) : t('This file differs from the ECU’s tune in {count} places.', { count: found.places })}`}</p>`;
  if (sheet.said) body += `<p class="why bad">${esc(sheet.said)}</p>`;
  for (const group of groups) {
    const [title, note] = names[group.id], places = group.items.reduce((sum, item) => sum + placesOf(item), 0);
    const ticked = group.items.filter((item) => sheet.ticked.has(item.id)).length;
    body += `<label class="diff-group"><input type="checkbox" data-group="${group.id}"${ticked === group.items.length ? ' checked' : ''}>` +
      `<b>${esc(title)}</b><span class="count">${places}</span></label>` +
      `${note ? `<p class="why">${esc(note)}</p>` : ''}<div class="changes diffs">${group.items.map((item) => row(item, group.id)).join('')}</div>`;
  }
  if (found.axes.length) body += `<p class="why">${esc(t('Tables with other rows or columns are not compared cell by cell: {names}.', { names: found.axes.join(', ') }))}</p>`;
  if (found.places && !found.can) body += `<p class="why bad">${esc(found.why || '')}</p>`;
  else if (found.places) body += `<p class="why">${t('It goes into the ECU’s working memory and is read back, as any change: then save it to the ECU, or put the ECU back.')}</p>`;
  const count = found.groups.flatMap((group) => group.items).filter((item) => sheet.ticked.has(item.id)).reduce((sum, item) => sum + placesOf(item), 0);
  const write = `<button class="primary" data-diff="write" type="button"${count && found.can && !sheet.busy ? '' : ' disabled'}>${t('Write {count} to the ECU', { count })}</button>`;
  showSheet('differences', copy ? t('The ECU is back') : t('Compare with the ECU'), body, copy
    ? `<button class="ghost${sheet.sure ? ' sure' : ''}" data-diff="drop" type="button">${sheet.sure ? t('Give up what was changed here? Press again') : t('Take the ECU’s tune')}</button>
       <button class="ghost" data-diff="close" type="button">${t('Not now')}</button>${write}`
    : `<button class="ghost" data-diff="close" type="button">${t('Close')}</button>${write}`);
}

/** Ask the app what sets the tune on show apart from the ECU's, and lay it out. */
export async function openDifferences() {
  let found;
  try {
    found = await busyWith(t('Comparing with the ECU…'), () => api('/api/differences'));
  } catch (error) {
    notify(t('The comparison could not be made: {error}', { error: ending(error.message) }));
    return;
  }
  // to be written unless a person says otherwise: everything but what the ECU changed itself
  const ticked = found.groups.filter((group) => group.id !== 'theirs').flatMap((group) => group.items.map((item) => item.id));
  Object.assign(sheet, { found, ticked: new Set(ticked), sure: false, said: null, busy: false });
  paint();
}

/** The app's state was fetched anew: lay the sheet out by itself once for each time the ECU came back with something
 *  to decide (connection.js calls this). */
export function differencesAsked(info) {
  const copy = info.copy;
  if (!copy || !copy.waiting || !copy.shown) { if (!copy) app.copyAsked = null; return; }
  if (app.copyAsked === copy.asked) return;
  app.copyAsked = copy.asked;
  if ($('sheet').hidden) openDifferences();
}

async function write() {
  const items = [...sheet.ticked];
  sheet.busy = true;
  paint();
  let done;
  try {
    done = await busyWith(t('Writing to the ECU…'), () => post('/api/differences/write', { items }));
  } catch (error) {
    sheet.busy = false;
    sheet.said = ending(error.message);
    paint();
    return;
  }
  sheet.busy = false;
  await afterEdit();                                    // what is on show, and what is not saved, as it is now
  if (done.failed.length) {                             // what was not taken stays to be looked at
    const failed = done.failed.map((one) => `${one.what}: ${ending(one.why)}`).join(' ');
    try { sheet.found = await api('/api/differences'); } catch { closeSheet(); notify(t('Not written: {what}', { what: failed })); return; }
    const still = new Set(sheet.found.groups.flatMap((group) => group.items.map((item) => item.id)));
    sheet.ticked = new Set(items.filter((id) => still.has(id)));
    sheet.said = t('Not written: {what}', { what: failed });
    paint();
    return;
  }
  closeSheet();
  if (done.written.length) {
    notify(t('Written to the ECU: {what}. The engine runs on it from the ECU’s working memory; Save to ECU keeps it.', { what: done.written.join(', ') }));
  }
}

async function drop() {
  if (!sheet.sure) { sheet.sure = true; paint(); return; }      // what was changed here would be gone: it asks once more, in place
  try {
    await post('/api/copy/drop', {});
  } catch (error) {
    sheet.said = ending(error.message);
    sheet.sure = false;
    paint();
    return;
  }
  closeSheet();
  await afterEdit();
}

export function wireDifferences() {
  $('sheet').addEventListener('click', (event) => {
    if (sheetKind() !== 'differences') return;
    const button = event.target.closest('button[data-diff]');
    if (!button || button.disabled) return;
    if (button.dataset.diff === 'close') closeSheet();
    else if (button.dataset.diff === 'write') write();
    else if (button.dataset.diff === 'drop') drop();
  });
  $('sheet').addEventListener('change', (event) => {
    if (sheetKind() !== 'differences') return;
    const one = event.target.closest('input[data-item]'), all = event.target.closest('input[data-group]');
    if (one) { if (one.checked) sheet.ticked.add(one.dataset.item); else sheet.ticked.delete(one.dataset.item); }
    if (all) {
      const group = sheet.found.groups.find((entry) => entry.id === all.dataset.group);
      for (const item of group ? group.items : []) { if (all.checked) sheet.ticked.add(item.id); else sheet.ticked.delete(item.id); }
    }
    if (one || all) { sheet.sure = false; paint(); }
  });
}
