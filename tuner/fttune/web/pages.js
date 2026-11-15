// fttune, part of the page
// A page of settings: one entry of the list as FT Manager's own screen for it, in blocks, with fields that are
// changed in place. What FT Manager would not let be used with the tune as it is, is shown as off.

import { $, api, app, esc, prefs } from './core.js';
import { t } from './i18n.js';
import { axesOf, buildTableList, clearStage, dock, helpHtml, leaveCopy, openTo, renderTable, TAGS } from './tables.js';
import { afterEdit, dropPick, pick, pickPress, sendEdit } from './editing.js';
import { notify } from './menu.js';

// changes to settings go to the app one after another: each takes it a moment, and the next starts from its result
const queue = { chain: Promise.resolve(), waiting: 0 };

/** The parts of a page: the entries of FT Manager a page of ours puts together, or the page itself. */
const partsOf = (page) => (page.parts ? page.parts.filter((part) => prefs().show_off || !part.off) : [page]);

/** The tables a page draws, in their order. */
const drawnOf = (page) => partsOf(page).flatMap((part) => part.tables.filter((table) => table.drawn));

/** Show one entry's page, its tables read first so that it is drawn whole at once. ``focus``: the table of it to be at;
 *  ``fresh``: read its tables from the ECU again. */
export async function showPage(entry, focus = null, fresh = false) {
  const again = app.entry === entry && app.page;
  if (!again) {
    app.parameter = null;
    app.table = null;
    dropPick();
    openTo((item) => item.id === entry && item.page);
  }
  app.entry = entry;
  buildTableList();
  let page = null;
  const tables = new Map();
  try {
    page = await api(`/api/page?entry=${encodeURIComponent(entry)}`);
    const drawn = drawnOf(page);
    const read = await Promise.all(drawn.map((table) => api(`/api/table?parameter=${table.parameter}${fresh ? '&fresh=1' : ''}`).catch(() => null)));
    drawn.forEach((table, i) => tables.set(table.parameter, read[i]));
  } catch { /* said below */ }
  if (app.entry !== entry) return;                     // something else was picked meanwhile
  app.page = page;
  app.cards = tables;
  if (focus != null && tables.get(focus)) {
    if (app.parameter !== focus) dropPick();
    app.parameter = focus;
  }
  renderPage(again && focus == null, focus);
}

const tipped = (text) => (text ? ` data-tip="${esc(text)}"` : '');

const toggle = (row, can, why) => {
  const on = row.value === 'true';
  if (!can) return `<span class="toggle${on ? ' on' : ''}" role="img" aria-label="${esc(on ? t('on') : t('off'))}"${tipped(why)}><i></i></span>`;
  return `<button type="button" class="toggle${on ? ' on' : ''}" data-path="${esc(row.path)}" data-to="${on ? 'false' : 'true'}" aria-pressed="${on}"` +
    `${row.gates ? ` data-gates="${esc(row.gates)}"` : ''}><i></i></button>`;
};

// FT Manager's note on a field, or on a block: a mark that shows it, not a paragraph in the way of the fields
const info = (text) => `<button type="button" class="info" data-tip="${esc(text)}" aria-label="${esc(text)}">i</button>`;

const GATE_OFF = () => t('Not used while the switch beside it is off.');      // (said when shown: in the page's language)
const SEG_MOST = 4;                    // more choices than this are always a list
const LONG_NOTE = 120;                 // a note longer than this is cut to two lines; the whole of it is its tip

/** What a choice says it is set to. */
const chosen = (row) => {
  const now = row.options.find((option) => option.value === row.value);
  return now ? now.label : row.value;
};

/** One field: what it is called, and the thing to change it with. */
function rowHtml(row, allowed, offWhy) {
  const can = allowed && !row.fixed, why = row.why || offWhy || '';
  const reason = !allowed && why ? why : row.fixed ? t('Shown, not changed from here.') : '';
  let field = '';
  if (row.kind === 'switch') {
    field = toggle(row, can, reason);
  } else if (row.kind === 'choice') {
    // buttons side by side while they fit the room such a field has (the same for every one of a page, the whole
    // line where it has no label), a list otherwise: both are made, and fitChoices() shows the one that fits. The
    // buttons never wrap onto a second line.
    const label = chosen(row);
    const select = `<select data-path="${esc(row.path)}"${can ? '' : ' disabled'}${label.length > 26 ? tipped(label) : ''}>${row.options.map((option) =>
      `<option value="${esc(option.value)}"${option.value === row.value ? ' selected' : ''}${option.disabled ? ' disabled' : ''}>${esc(option.label)}</option>`).join('')}` +
      `${row.options.some((option) => option.value === row.value) ? '' : `<option selected>${esc(row.value)}</option>`}</select>`;
    const seg = row.options.length > SEG_MOST ? '' : `<span class="seg" role="group" aria-label="${esc(row.label)}">${row.options.map((option) =>
      `<button type="button" data-path="${esc(row.path)}" data-to="${esc(option.value)}" aria-pressed="${option.value === row.value}"` +
      `${can && !option.disabled ? '' : ' disabled'}${tipped(option.disabled ? option.why : '')}>${esc(option.label)}</button>`).join('')}</span>`;
    field = seg + select;
  } else if (row.kind !== 'number') {
    field = `<b>${esc(row.value)}</b>`;
  } else {
    // a box to type in, and the room for its unit whether it has one or not, so that the boxes of a block line up.
    // One that waits for a switch beside it is greyed while that is off
    const limits = row.min != null && row.max != null ? t('from {min} up to {max}', { min: row.min, max: row.max })
      : row.min != null ? t('from {min}', { min: row.min }) : row.max != null ? t('up to {max}', { max: row.max }) : '';
    const waits = Boolean(row.gate && row.gate.value !== 'true');
    field = `${row.gate ? toggle({ path: row.gate.path, value: row.gate.value, gates: row.path }, can, reason) : ''}` +
      `<input class="num" data-path="${esc(row.path)}" data-was="${esc(row.value)}" value="${esc(row.value)}" inputmode="decimal" autocomplete="off" spellcheck="false"` +
      `${row.min != null ? ` data-min="${row.min}"` : ''}${row.max != null ? ` data-max="${row.max}"` : ''} data-limits="${esc(limits)}"` +
      `${can && !waits ? '' : ' disabled'} aria-label="${esc(row.label)}"${tipped(can && waits ? GATE_OFF() : limits)}>` +
      `<span class="unit">${esc(row.unit || '')}</span>`;
  }
  const kind = row.kind === 'choice' ? ` choice${row.options.length > SEG_MOST ? ' squeezed' : ''}${row.label ? '' : ' bare'}` : '';
  return `<div class="row${kind}${allowed ? '' : ' off'}"${tipped(reason)}><span class="what">${esc(row.label)}` +
    `${row.hint ? info(row.hint) : ''}</span><span class="field">${field}</span></div>`;
}

/** A field that is shown and not changed from here: a line at the foot of its block, read and passed over. */
function factHtml(row) {
  let value = row.value;
  if (row.kind === 'switch') value = row.value === 'true' ? 'on' : 'off';
  else if (row.kind === 'choice') value = chosen(row);
  const why = row.several ? t('FT Manager sets several settings from this field; it is shown, not changed from here.')
    : t('Shown, not changed from here.');
  return `<span class="fact"${tipped(why)}>${row.label ? `<span class="what">${esc(row.label)}</span>` : ''}` +
    `<b>${esc(value)}</b>${row.unit ? `<span class="unit">${esc(row.unit)}</span>` : ''}</span>`;
}

const noteHtml = (note) => (note.length > LONG_NOTE ? `<p class="note long"${tipped(note)}>${esc(note)}</p>` : `<p class="note">${esc(note)}</p>`);

function blockHtml(block, can, pageWhy, inner = false) {
  const editOff = prefs().edit_off;
  const off = Boolean(block.disabled), waits = Boolean(block.idle);
  const why = block.why || pageWhy || '';
  const rows = block.rows.filter((row) => !row.fixed).map((row) => rowHtml(row, can && (editOff || !(row.disabled || off)), why)).join('');
  const facts = block.rows.filter((row) => row.fixed).map(factHtml).join('');
  const head = block.title || block.switch
    ? `<header><h2>${esc(block.title)}${off ? TAGS.off(why) : ''}</h2>${block.switch ? rowHtml({ ...block.switch, label: '' }, can && (editOff || !(off || block.switch.disabled)), block.switch.why || why).replace('class="row', 'class="row own') : ''}</header>` : '';
  const body = `${rows ? `<div class="rows">${rows}</div>` : ''}` +
    `${(block.blocks || []).map((within) => blockHtml(within, can, why, true)).join('')}`;
  // what is only shown, and FT Manager's notes, at the foot of the block: the fields come first
  const foot = facts || (block.notes || []).length
    ? `<footer class="foot">${facts ? `<div class="facts">${facts}</div>` : ''}${(block.notes || []).map(noteHtml).join('')}</footer>` : '';
  return `<section class="block${off || waits ? ' off' : ''}${inner ? ' inner' : ''}">${head}` +
    `${off && why ? `<p class="why">${esc(why)}</p>` : ''}${inner ? body : body ? `<div class="body">${body}</div>` : ''}${foot}</section>`;
}

// ---- how the blocks of a page are set side by side ---------------------------------------------------------------
// In rows that fill the width, every block of a row as tall as the others. Which blocks share a row and how wide
// each one is, is whatever leaves the least room unused; a wide block sets its fields in columns of its own.

const TRACKS = 12, COLUMN = 330, GAP = 12;                 // the grid's tracks; the least width of a column and the gap, px
const packing = { sizes: [], columns: 0 };

/** How much a block holds, in lines: its heading, all of its fields, and the tallest thing that cannot be divided. */
function weigh(block) {
  const lines = (text, each) => Math.ceil(String(text || '').length / each);
  let head = block.title || block.switch ? 1 : 0;
  if (block.disabled && block.why) head += 0.5 * lines(block.why, 60);
  const items = block.rows.filter((row) => !row.fixed).map((row) => 1 + (String(row.label || '').length > 34 ? 0.6 : 0));
  for (const within of block.blocks || []) { const size = weigh(within); items.push(0.5 + size.head + size.body); }
  // the foot: what is only shown runs along one line, a note takes two at the most
  const facts = block.rows.filter((row) => row.fixed).map((row) => `${row.label} ${row.value}`).join('   ');
  if (facts) items.push(0.2 + 0.7 * lines(facts, 50));
  for (const note of block.notes || []) items.push(0.25 + 0.6 * Math.min(2, lines(note, 55)));
  return { head, body: items.reduce((sum, one) => sum + one, 0), tallest: Math.max(0, ...items) };
}

/** Every way of dividing ``total`` columns among ``parts`` blocks, and the even one. */
function shares(total, parts) {
  const found = [];
  const walk = (left, need, taken) => {
    if (need === 1) { found.push([...taken, left]); return; }
    for (let one = 1; one <= left - need + 1; one += 1) walk(left - one, need - 1, [...taken, one]);
  };
  walk(total, parts, []);
  if (total % parts) found.push(new Array(parts).fill(total / parts));
  return found;
}

/** [{ width in columns, columns of fields inside }] for each block: the rows of blocks that waste the least room. */
function arrange(sizes, columns) {
  const count = sizes.length, best = new Array(count + 1).fill(null);
  best[count] = { cost: 0 };
  for (let at = count - 1; at >= 0; at -= 1) {
    for (let many = 1; many <= Math.min(columns, count - at); many += 1) {
      for (const widths of shares(columns, many)) {
        const inside = widths.map((width) => Math.max(1, Math.floor(width + 1e-6)));
        const bodies = inside.map((cols, i) => Math.max(sizes[at + i].tallest, Math.ceil(2 * sizes[at + i].body / cols) / 2));
        const height = Math.max(...bodies.map((body, i) => body + sizes[at + i].head));
        let unused = 0;                                     // room inside the blocks of this row that holds nothing
        widths.forEach((width, i) => { unused += width * (height - sizes[at + i].head) - width / inside[i] * sizes[at + i].body; });
        const cost = height + 1.1 + 0.6 * unused / columns + best[at + many].cost;
        if (!best[at] || cost < best[at].cost - 1e-9) best[at] = { cost, next: at + many, row: widths.map((width, i) => ({ width, inside: inside[i] })) };
      }
    }
  }
  const out = [];
  for (let at = 0; at < count; at = best[at].next) out.push(...best[at].row);
  return out;
}

function packBlocks(force = false) {
  const holders = [...$('feature-page').querySelectorAll('.blocks')];       // one for each part of the page
  if (!holders.length || !holders[0].clientWidth) return;
  const columns = Math.max(1, Math.min(4, Math.floor((holders[0].clientWidth + GAP) / (COLUMN + GAP))));
  if (!force && columns === packing.columns) return;
  packing.columns = columns;
  holders.forEach((holder, at) => {
    const blocks = [...holder.children], placed = arrange(packing.sizes[at] || [], columns);
    blocks.forEach((block, index) => {
      const place = placed[index] || { width: columns, inside: 1 };
      block.style.gridColumn = `span ${Math.round(TRACKS * place.width / columns)}`;
      block.style.setProperty('--columns', place.inside);
    });
  });
}

/** Each field to choose in as buttons side by side where they fit its room, as a list where they do not. */
function fitChoices() {
  const box = $('feature-page');
  if (!box.clientWidth) return;
  const rows = [...box.querySelectorAll('.row.choice')].filter((row) => row.querySelector('.seg'));
  rows.forEach((row) => row.classList.remove('squeezed'));
  const tight = rows.filter((row) => { const seg = row.querySelector('.seg'); return seg.scrollWidth > seg.clientWidth + 0.5; });
  tight.forEach((row) => row.classList.add('squeezed'));
}

/** A table the page draws: its card, which the table is drawn into (or a copy of it, see tables.js). */
function cardHtml(table) {
  const read = app.cards.get(table.parameter);
  const empty = !read ? t('This table could not be read.') : !read.rows.length || !read.columns.length ? t('This table is empty in this tune.') : '';
  const axes = read && !empty ? axesOf(read) : '';
  return `<section class="t-card${empty ? ' bare' : ''}" data-parameter="${table.parameter}"><header><h2>${esc(table.title)}</h2>` +
    `<span class="sub"${tipped(axes)}>${esc(axes)}</span></header>` +
    `<div class="t-slot">${empty ? `<p class="hint">${esc(empty)}</p>` : ''}</div></section>`;
}

const COLUMN_PX = 34;                  // the room a column of a grid needs to be read at the grid's own size
const TWO_FROM = 720;                  // the width of a page from which its tables go two to a row

/** Which tables go two to a row: those whose grid can be read in half the width. One left without a partner, and a
 *  wider one, take the whole row; on a narrow page every one does. Worked out on the page as it is laid out. */
function pairCards() {
  for (const holder of $('feature-page').querySelectorAll('.t-cards')) {
    const cards = [...holder.children], half = (holder.clientWidth - 14) / 2;
    const fits = cards.map((card) => {
      const read = app.cards.get(Number(card.dataset.parameter));
      if (!read || !read.columns.length || holder.clientWidth < TWO_FROM) return false;
      return read.columns.length * COLUMN_PX + (read.rows.length > 1 ? 60 : 20) <= half;
    });
    const wide = fits.map((one) => !one);
    let run = 0;
    fits.forEach((one, at) => {
      if (one) { run += 1; return; }
      if (run % 2) wide[at - 1] = true;
      run = 0;
    });
    if (run % 2) wide[cards.length - 1] = true;
    cards.forEach((card, at) => card.classList.toggle('wide', wide[at]));
  }
}

/** One part of a page: FT Manager's blocks of one entry (``head``), its tables to draw (``cards``), and buttons for those
 *  it does not draw (``tail``). ``named``: the page puts several together. */
function partHtml(part, named, can, state, pageName) {
  const offToo = prefs().show_off, editOff = prefs().edit_off;
  let html = '', tail = '';
  const flip = part.switch ? rowHtml({ kind: 'switch', label: '', path: part.switch.path, value: String(part.switch.on) }, can, state.edit.why).replace('class="row', 'class="row own') : '';
  if (named && (part.blocks.length || !part.tables.some((table) => table.drawn)) && (part.name !== pageName || flip || part.off)) {
    // its name, with its switch where it is a feature: a part with nothing but a table is called by the table's card,
    // and one that has the page's name and nothing to switch needs no heading under the page's own
    html += `<div class="part-head"><h2>${esc(part.name)}${part.off ? TAGS.off(part.why) : ''}</h2>${flip}</div>`;
    if (part.off) html += `<p class="why">${esc(part.why || '')}${editOff ? '' : ` ${t('Its settings are shown as they are; they are changed once it is on.')}`}</p>`;
  } else if (!named && (part.switch || part.off)) {
    // the feature's own switch (FT Manager keeps it on its "Map options" screen): here too, so that it is switched on where it is
    html += `<div class="feature-switch${part.off ? ' off' : ''}"><span>${part.off ? t('<b>Off.</b> {why}', { why: esc(part.why || '') }) : t('<b>On</b> in this tune.')}` +
      `${part.off && !editOff ? ` ${t('Its settings are shown as they are; they are changed once it is on.')}` : ''}</span>${flip}</div>`;
  }
  const partCan = can && (editOff || !part.off);
  if (part.blocks.length) {
    html += `<div class="blocks">${part.blocks.map((block) => blockHtml(block, partCan, part.off ? part.why : '')).join('')}</div>`;
    packing.sizes.push(part.blocks.map(weigh));
  }
  const drawn = part.tables.filter((table) => table.drawn && app.cards.has(table.parameter));
  const other = part.tables.filter((table) => !drawn.includes(table) && (offToo || !table.off));
  if (other.length) {
    tail += `${drawn.length ? '' : '<h2 class="part">Tables</h2>'}<div class="cards">${other.map((table) =>
      `<button type="button" data-parameter="${table.parameter}"${table.off ? ' class="unused"' : ''}${tipped(table.off ? table.why : '')}>${esc(table.title)}${table.off ? TAGS.off(table.why) : ''}</button>`).join('')}</div>`;
  }
  return { head: html, cards: drawn, tail, left: part.tables.filter((table) => table.off && !offToo).length };
}

/** Draw every table of the page into its card: each in turn, leaving a copy, and the one worked on last. */
function drawCards(focus) {
  const box = $('feature-page');
  const cards = [...box.querySelectorAll('.t-card:not(.bare)')];
  app.cardsTurn = cards.some((card) => app.cards.get(Number(card.dataset.parameter)).rows.length > 1);
  if (!cards.length) { app.parameter = null; app.table = null; return; }
  const here = cards.find((card) => Number(card.dataset.parameter) === app.parameter) || cards[0];
  // the chosen cells belong to the table worked on, not to the copies, and not to another table taking its place
  const chosen = Number(here.dataset.parameter) === app.parameter ? pick.cells : new Set();
  pick.cells = new Set();
  for (const card of cards) {
    if (card === here) continue;
    app.parameter = Number(card.dataset.parameter);
    app.table = app.cards.get(app.parameter);
    dock(card);
    renderTable();
    leaveCopy();
  }
  pick.cells = chosen;
  if (Number(here.dataset.parameter) !== app.parameter || app.table !== app.cards.get(Number(here.dataset.parameter))) {
    app.parameter = Number(here.dataset.parameter);
    app.table = app.cards.get(app.parameter);
  }
  dock(here);
  renderTable();
  here.classList.add('here');
  if (focus != null && Number(here.dataset.parameter) === focus) here.scrollIntoView({ block: 'nearest' });
}

/** Make another card of the page the table worked on; the one it leaves keeps a copy. */
function takeCard(card) {
  const was = app.card;
  leaveCopy();
  if (was) was.classList.remove('here');
  dropPick();
  app.parameter = Number(card.dataset.parameter);
  app.table = app.cards.get(app.parameter);
  dock(card);
  renderTable();
  card.classList.add('here');
  buildTableList();
}

export function renderPage(keepPlace = false, focus = null) {
  const page = app.page, box = $('feature-page'), place = keepPlace ? box.scrollTop : 0;
  clearStage();
  if (!page) {
    $('table-title').textContent = t('Settings');
    $('table-empty').hidden = false;
    $('table-empty').textContent = app.info && app.info.unit_settings && !app.info.unit_settings.known && !app.info.viewing && app.info.connected
      ? (app.info.unit_settings.why || t('The ECU’s settings are still being read.')) : t('This tune has no such page.');
    return;
  }
  const state = app.info;
  const can = state.edit.can && state.edit.settings !== false;
  $('table-crumb').textContent = page.heading || '';
  $('table-title').innerHTML = `${esc(page.name)}${page.off ? TAGS.off(page.why) : ''}`;
  let html = '';
  if (!can && state.edit.why) html += `<p class="why">${esc(state.edit.why)}</p>`;
  packing.sizes = [];
  const parts = partsOf(page);
  // the tables of parts that follow each other with nothing between them (parts that are only a table) share rows
  let run = [], left = 0;
  const flush = () => { if (run.length) html += `<div class="t-cards">${run.map(cardHtml).join('')}</div>`; run = []; };
  for (const part of parts) {
    const piece = partHtml(part, Boolean(page.parts), can, state, page.name);
    if (piece.head) { flush(); html += piece.head; }
    run.push(...piece.cards);
    if (piece.tail) { flush(); html += piece.tail; }
    left += piece.left;
  }
  flush();
  // said once, at the foot, so that it comes between no tables
  if (left) html += `<p class="hint">${left === 1 ? t('{count} table of this page is not in use with the tune as it is, and left out.', { count: left })
    : t('{count} tables of this page are not in use with the tune as it is, and left out.', { count: left })}</p>`;
  // FT Manager's help, for each of its entries on the page
  for (const part of parts.filter((one) => one.help)) {
    html += `<details class="ft-help"><summary>${t('FT Manager’s own help text')}${page.parts ? `: ${esc(part.name)}` : ''}</summary><div>${helpHtml(part.help)}</div></details>`;
  }
  box.innerHTML = html;
  box.hidden = false;
  packBlocks(true);
  fitChoices();
  pairCards();
  drawCards(focus);
  if (focus == null) box.scrollTop = place;
}

/** Send one change of a setting; the field shows it at once, and what is true is drawn when the app has answered. */
function change(path, value, node) {
  if (node) node.classList.add('pending');
  queue.waiting += 1;
  queue.chain = queue.chain.then(async () => {
    await sendEdit('setting', { path, value });
    queue.waiting -= 1;
    if (queue.waiting === 0) await afterEdit();            // also when it was refused: the field goes back to what holds
  });
}

export function wirePages() {
  const box = $('feature-page');
  // a wider or narrower window: the blocks are set out anew, and each field to choose in takes the form that fits
  new ResizeObserver(() => { packBlocks(); fitChoices(); }).observe(box);
  // a press on the copy of a table makes it the table worked on, and goes on to the cell under the pointer, to choose
  // it. Not to a point of a curve: pulling one changes the tune, and a press that only picks a table must not
  box.addEventListener('mousedown', (event) => {
    const card = event.target.closest('.t-card');
    if (!card || card === app.card || !card.querySelector('.copy') || event.button !== 0) return;
    takeCard(card);
    const under = document.elementFromPoint(event.clientX, event.clientY);
    if (!under) return;
    const press = { button: 0, target: under, clientX: event.clientX, clientY: event.clientY, metaKey: event.metaKey, ctrlKey: event.ctrlKey,
      shiftKey: event.shiftKey, preventDefault: () => event.preventDefault() };
    if (under.closest('#grid')) pickPress(press);
  }, true);
  box.addEventListener('click', (event) => {
    const table = event.target.closest('button[data-parameter]');
    if (table) { window.location.hash = `#tables/${table.dataset.parameter}`; return; }
    const button = event.target.closest('button[data-path][data-to]');
    if (!button || button.disabled) return;
    if (button.classList.contains('toggle')) {
      const on = button.dataset.to === 'true';
      button.classList.toggle('on', on);
      button.setAttribute('aria-pressed', String(on));
      button.dataset.to = on ? 'false' : 'true';
      if (button.dataset.gates) {                    // the box beside it is used, or not, from now on
        const input = button.parentElement.querySelector('input.num');
        if (input) {
          input.disabled = !on;
          input.dataset.tip = on ? input.dataset.limits : GATE_OFF();
        }
      }
      change(button.dataset.path, on ? 'true' : 'false', button);
      return;
    }
    if (button.getAttribute('aria-pressed') === 'true') return;
    for (const other of button.parentElement.children) other.setAttribute('aria-pressed', String(other === button));
    const select = button.closest('.field').querySelector('select');
    if (select) select.value = button.dataset.to;
    change(button.dataset.path, button.dataset.to, button.parentElement);
  });
  box.addEventListener('change', (event) => {
    const select = event.target.closest('select[data-path]');
    if (!select) return;
    const seg = select.closest('.field').querySelector('.seg');
    if (seg) for (const one of seg.children) one.setAttribute('aria-pressed', String(one.dataset.to === select.value));
    change(select.dataset.path, select.value, select);
  });
  const commit = (input) => {
    const typed = input.value.trim().replace(',', '.');
    if (typed === input.dataset.was || input.disabled) { input.value = input.dataset.was; return; }
    // not a number, or beyond what FT Manager lets this field hold: it is not sent, and the box says so for a moment
    const beyond = (input.dataset.min !== undefined && Number(typed) < Number(input.dataset.min)) || (input.dataset.max !== undefined && Number(typed) > Number(input.dataset.max));
    if (!/^[-+]?(\d+\.?\d*|\.\d+)$/.test(typed) || beyond) {
      if (beyond) notify(t('{field} holds {limits}.', { field: input.getAttribute('aria-label') || t('This field'), limits: input.dataset.limits }));
      input.value = input.dataset.was;
      input.classList.add('bad');
      setTimeout(() => input.classList.remove('bad'), 900);
      return;
    }
    input.dataset.was = typed;
    input.value = typed;
    change(input.dataset.path, typed, input);
  };
  box.addEventListener('keydown', (event) => {
    const input = event.target.closest('input.num');
    if (!input) return;
    if (event.key === 'Enter') { event.preventDefault(); commit(input); input.blur(); }
    if (event.key === 'Escape') { event.stopPropagation(); input.value = input.dataset.was; input.blur(); }
  });
  box.addEventListener('focusout', (event) => {
    const input = event.target.closest('input.num');
    if (input) commit(input);
  });
  box.addEventListener('focusin', (event) => {
    const input = event.target.closest('input.num');
    if (input) input.select();
  });
}
