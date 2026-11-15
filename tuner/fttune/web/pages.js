// fttune, part of the page
// A page of settings: one entry of the list as FT Manager's own screen for it, in blocks, with fields that are
// changed in place. What FT Manager would not let be used with the tune as it is, is shown as off.

import { $, api, app, esc, prefs } from './core.js';
import { buildTableList, clearStage, helpHtml, openTo, TAGS } from './tables.js';
import { afterEdit, dropPick, sendEdit } from './editing.js';
import { notify } from './menu.js';

// changes to settings go to the app one after another: each takes it a moment, and the next starts from its result
const queue = { chain: Promise.resolve(), waiting: 0 };

export async function showPage(entry) {
  const again = app.entry === entry && app.page;
  app.entry = entry;
  app.parameter = null;
  app.table = null;
  dropPick();
  if (!again) openTo((item) => item.id === entry && item.page);
  buildTableList();
  let page = null;
  try { page = await api(`/api/page?entry=${encodeURIComponent(entry)}`); } catch { /* said below */ }
  if (app.entry !== entry || app.parameter != null) return;          // something else was picked meanwhile
  app.page = page;
  renderPage(again);
}

const toggle = (row, can, why) => {
  const on = row.value === 'true';
  if (!can) return `<span class="toggle${on ? ' on' : ''}" role="img" aria-label="${on ? 'on' : 'off'}" title="${esc(why || '')}"><i></i></span>`;
  return `<button type="button" class="toggle${on ? ' on' : ''}" data-path="${esc(row.path)}" data-to="${on ? 'false' : 'true'}" aria-pressed="${on}" title="Click to switch ${on ? 'off' : 'on'}"><i></i></button>`;
};

/** One field: what it is called, and the thing to change it with. */
function rowHtml(row, can, offWhy) {
  const usable = can && !row.fixed, why = row.why || offWhy || '';
  const reason = !can && why ? why : row.fixed && row.kind !== 'text' ? 'Shown, not changed from here' : '';
  let field = '';
  if (row.kind === 'switch') {
    field = toggle(row, usable, reason);
  } else if (row.kind === 'choice' && row.fixed) {
    const now = row.options.find((option) => option.value === row.value);
    field = `<b>${esc(now ? now.label : row.value)}</b>`;
  } else if (row.kind === 'choice') {
    // side by side while they fit the room such a field has, which is the same for every one of a page (the whole
    // line where the field has no label); a list to choose from otherwise
    const wide = row.options.reduce((sum, option) => sum + option.label.length, 0) * 6.2 + row.options.length * 19;
    const short = row.options.length <= 4 && wide <= (row.label ? 236 : 330);
    if (short) {
      field = `<span class="seg${usable ? '' : ' fixed'}" role="group">${row.options.map((option) =>
        `<button type="button" data-path="${esc(row.path)}" data-to="${esc(option.value)}" aria-pressed="${option.value === row.value}"` +
        `${usable && !option.disabled ? '' : ' disabled'} title="${esc(option.disabled ? option.why || '' : '')}">${esc(option.label)}</button>`).join('')}</span>`;
    } else {
      field = `<select data-path="${esc(row.path)}"${usable ? '' : ' disabled'}>${row.options.map((option) =>
        `<option value="${esc(option.value)}"${option.value === row.value ? ' selected' : ''}${option.disabled ? ' disabled' : ''}>${esc(option.label)}</option>`).join('')}` +
        `${row.options.some((option) => option.value === row.value) ? '' : `<option selected>${esc(row.value)}</option>`}</select>`;
    }
  } else if (row.kind === 'number' && !row.fixed) {
    const limits = [row.min != null ? `from ${row.min}` : '', row.max != null ? `up to ${row.max}` : ''].filter(Boolean).join(' ');
    field = `${row.gate ? toggle({ path: row.gate.path, value: row.gate.value }, can, reason) : ''}` +
      `<input class="num" data-path="${esc(row.path)}" data-was="${esc(row.value)}" value="${esc(row.value)}" inputmode="decimal" autocomplete="off" spellcheck="false"` +
      `${row.min != null ? ` data-min="${row.min}"` : ''}${row.max != null ? ` data-max="${row.max}"` : ''}` +
      `${usable ? '' : ' disabled'} aria-label="${esc(row.label)}" title="${esc(limits)}">${row.unit ? `<span class="unit">${esc(row.unit)}</span>` : ''}`;
  } else {
    field = `<b>${esc(row.value)}</b>${row.unit ? `<span class="unit">${esc(row.unit)}</span>` : ''}`;
  }
  const choice = row.kind === 'choice' && !row.fixed ? ` choice${row.label ? '' : ' bare'}` : '';
  return `<div class="row${choice}${can ? '' : ' off'}" title="${esc(reason)}"><span class="what">${esc(row.label)}` +
    `${row.hint ? `<small>${esc(row.hint)}</small>` : ''}</span><span class="field">${field}</span></div>`;
}

function blockHtml(block, can, pageWhy, inner = false) {
  const editOff = prefs().edit_off;
  const off = Boolean(block.disabled), waits = Boolean(block.idle);
  const why = block.why || pageWhy || '';
  const rows = block.rows.map((row) => rowHtml(row, can && (editOff || !(row.disabled || off)), why)).join('');
  const head = block.title || block.switch
    ? `<header><h2>${esc(block.title)}${off ? TAGS.off(why) : ''}</h2>${block.switch ? rowHtml({ ...block.switch, label: '' }, can && (editOff || !(off || block.switch.disabled)), block.switch.why || why).replace('class="row', 'class="row own') : ''}</header>` : '';
  const body = `${rows ? `<div class="rows">${rows}</div>` : ''}` +
    `${(block.notes || []).map((note) => `<p class="hint">${esc(note)}</p>`).join('')}` +
    `${(block.blocks || []).map((within) => blockHtml(within, can, why, true)).join('')}`;
  return `<section class="block${off || waits ? ' off' : ''}${inner ? ' inner' : ''}">${head}` +
    `${off && why ? `<p class="why">${esc(why)}</p>` : ''}${inner ? body : `<div class="body">${body}</div>`}</section>`;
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
  const items = block.rows.map((row) => 1 + (row.hint ? 0.5 * lines(row.hint, 50) : 0) + (String(row.label || '').length > 34 ? 0.6 : 0));
  for (const note of block.notes || []) items.push(0.3 + 0.5 * lines(note, 55));
  for (const within of block.blocks || []) { const size = weigh(within); items.push(0.5 + size.head + size.body); }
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
  const holder = $('feature-page').querySelector('.blocks');
  if (!holder || !holder.clientWidth) return;
  const columns = Math.max(1, Math.min(4, Math.floor((holder.clientWidth + GAP) / (COLUMN + GAP))));
  if (!force && columns === packing.columns) return;
  packing.columns = columns;
  const blocks = [...holder.children], placed = arrange(packing.sizes, columns);
  blocks.forEach((block, index) => {
    const place = placed[index] || { width: columns, inside: 1 };
    block.style.gridColumn = `span ${Math.round(TRACKS * place.width / columns)}`;
    block.style.setProperty('--columns', place.inside);
  });
}

export function renderPage(keepPlace = false) {
  const page = app.page, box = $('feature-page'), place = keepPlace ? box.scrollTop : 0;
  clearStage();
  if (!page) {
    $('table-title').textContent = 'Settings';
    $('table-empty').hidden = false;
    $('table-empty').textContent = app.info && app.info.unit_settings && !app.info.unit_settings.known && !app.info.viewing && app.info.connected
      ? (app.info.unit_settings.why || 'The ECU’s settings are still being read.') : 'This tune has no such page.';
    return;
  }
  const info = app.info, offToo = prefs().show_off, editOff = prefs().edit_off;
  const can = info.edit.can && info.edit.settings !== false;
  $('table-crumb').textContent = page.heading || '';
  $('table-title').innerHTML = `${esc(page.name)}${page.off ? TAGS.off(page.why) : ''}`;
  let html = '';
  if (page.switch || page.off) {
    // the feature's own switch (FT Manager keeps it on its "Map options" screen): here too, so that it is switched on where it is
    const flip = page.switch ? rowHtml({ kind: 'switch', label: '', path: page.switch.path, value: String(page.switch.on) }, can, info.edit.why) : '';
    html += `<div class="feature-switch${page.off ? ' off' : ''}"><span>${page.off ? `<b>Off.</b> ${esc(page.why || '')}` : '<b>On</b> in this tune.'}` +
      `${page.off && !editOff ? ' Its settings are shown as they are; they are changed once it is on.' : ''}</span>${flip.replace('class="row', 'class="row own')}</div>`;
  }
  if (!can && info.edit.why) html += `<p class="why">${esc(info.edit.why)}</p>`;
  const pageCan = can && (editOff || !page.off);
  html += `<div class="blocks">${page.blocks.map((block) => blockHtml(block, pageCan, page.off ? page.why : '')).join('')}</div>`;
  packing.sizes = page.blocks.map(weigh);
  const tables = page.tables.filter((table) => offToo || !table.off);
  if (tables.length) {
    html += `<h2 class="part">Tables</h2><div class="cards">${tables.map((table) =>
      `<button type="button" data-parameter="${table.parameter}"${table.off ? ' class="unused"' : ''} title="${esc(table.off ? table.why || '' : '')}">${esc(table.title)}${table.off ? TAGS.off(table.why) : ''}</button>`).join('')}</div>`;
  }
  const left = page.tables.length - tables.length;
  if (left) html += `<p class="hint">${left} table${left === 1 ? '' : 's'} of this page ${left === 1 ? 'is' : 'are'} not in use with the tune as it is, and left out.</p>`;
  if (page.help) html += `<details class="ft-help"><summary>FT Manager’s own help text</summary><div>${helpHtml(page.help)}</div></details>`;
  box.innerHTML = html;
  box.hidden = false;
  packBlocks(true);
  box.scrollTop = place;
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
  new ResizeObserver(() => packBlocks()).observe(box);          // a wider or narrower window: the blocks are set out anew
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
      change(button.dataset.path, on ? 'true' : 'false', button);
      return;
    }
    if (button.getAttribute('aria-pressed') === 'true') return;
    for (const other of button.parentElement.children) other.setAttribute('aria-pressed', String(other === button));
    change(button.dataset.path, button.dataset.to, button.parentElement);
  });
  box.addEventListener('change', (event) => {
    const select = event.target.closest('select[data-path]');
    if (select) change(select.dataset.path, select.value, select);
  });
  const commit = (input) => {
    const typed = input.value.trim().replace(',', '.');
    if (typed === input.dataset.was || input.disabled) { input.value = input.dataset.was; return; }
    // not a number, or beyond what FT Manager lets this field hold: it is not sent, and the box says so for a moment
    const beyond = (input.dataset.min !== undefined && Number(typed) < Number(input.dataset.min)) || (input.dataset.max !== undefined && Number(typed) > Number(input.dataset.max));
    if (!/^[-+]?(\d+\.?\d*|\.\d+)$/.test(typed) || beyond) {
      if (beyond) notify(`${input.getAttribute('aria-label') || 'This field'} holds ${input.title}.`);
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
