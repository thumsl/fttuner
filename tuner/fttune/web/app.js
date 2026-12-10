// fttune, the page
// The page: its views, its theme, the loop that draws live values, and wiring everything up at the start.

import { $, api, app, backend, esc, FONT, isDark, readColours, store } from './core.js';
import { choose, t, useLanguage } from './i18n.js';
import { paintNumbers, refresh, renderAway, renderConnection, wireAway } from './connection.js';
import { buildTableList, canChange, fitColumns, fitRows, helpHtml, hideTooltip, measureGrid, pageOf, paintCursor, renderTable, showTable, showTooltip } from './tables.js';
import { renderPage, showPage, wirePages } from './pages.js';
import { wireTips } from './tips.js';
import { wireDialogs } from './dialogs.js';
import { wireDifferences } from './differences.js';
import { openScope, wireScope } from './scope.js';
import { closeIo, openIo, wireIo } from './io.js';
import { drawSurface, surface } from './charts.js';
import { afterEdit, sendEdit, wirePick } from './editing.js';
import { menuAct, wireMenu } from './menu.js';
import { buildTiles, openPicker, paintTiles, pickerChanged, record, renderDebug, renderPicker, spotlight, wireLive } from './live.js';
import { drawStrips, fetchLogSeries, logs, openLogs, wireLogs } from './logs.js';
import { wireComputed } from './computed.js';
import { wireTunePanel } from './tune-panel.js';
import { openEcuLogs, wireEcuLogs } from './ecu-logs.js';
import { wireSpot } from './search.js';
import { wireSend } from './sending.js';
import { closeDash, openDash, wireDash } from './dash.js';
import { closeAutotune, openAutotune, paintAutotune, wireAutotune } from './autotune.js';
import { wireReport } from './send-report.js';

export function paint() {
  requestAnimationFrame(paint);
  if (app.painted === app.frames) return;
  app.painted = app.frames;
  if (app.view !== 'dash') paintNumbers(app.vitals);      // the dash covers the whole page: nothing behind it is worth a repaint
  if (app.view === 'tables') {
    paintCursor();
    const frame = app.frame, table = app.table;
    if (table && table.slot != null && frame && frame.slot != null && frame.slot !== table.slot && !app.switching) {
      app.switching = true;                              // another map was selected on the unit: show its table
      (app.entry != null ? showPage(app.entry) : showTable(app.parameter)).finally(() => { app.switching = false; });
    }
  }
  if (app.view === 'live') paintTiles(app.frames % 3 === 0);
  if (app.view === 'autotune') paintAutotune();
  if (app.frames % 10 === 0) renderConnection();
}

/** Take the live values in for as long as this page is on show. A page that is not (a tab behind another, a window
 *  put away) lets go of its connection, and takes it up again when it is looked at. A browser keeps six connections
 *  to fttune for all its tabs together, and the live values hold one for as long as they come: every start of fttune
 *  opens one more tab, and with six left open none of them was answered any more. */
export function listen() {
  let stream = null, left;                               // left: the tune's revision when this page was last on show
  const follow = () => {
    if (document.hidden) {
      if (stream) { stream.close(); left = app.revision; }
      stream = null;
      return;
    }
    if (stream) return;
    app.history.clear();                                 // the traces begin again: what went by meanwhile was not seen
    stream = new EventSource(backend('/api/live'));
    stream.onmessage = (event) => {
      const frame = JSON.parse(event.data);
      app.frame = frame;
      app.frames += 1;
      record(frame);
      // the ECU's tune was changed, or what an agent may do, and not from this page: show it. (refresh() goes on
      // taking note of the revision while the page is not on show: what counts then is what it was when it left.)
      const known = left === undefined ? app.revision : left;
      left = undefined;
      if (app.info && frame.revision !== undefined && frame.revision !== known) {
        app.revision = frame.revision;
        afterEdit();
      }
    };
    // the browser reconnects on its own; refresh() notices if the program itself is gone
  };
  document.addEventListener('visibilitychange', follow);
  follow();
}

// ---- views, theme, start -------------------------------------------------------------------------

/** Draw again what is on screen: a page with the tables it draws, or a table alone. */
export function redraw() {
  if (app.entry != null) { if (app.page) renderPage(true); } else renderTable();
}

export function route() {
  const [name, argument, focus] = window.location.hash.slice(1).split('/');
  const views = ['tables', 'autotune', 'live', 'logs', 'scope', 'io', 'dash'];
  app.view = name === 'page' || name === 'feature' ? 'tables' : views.includes(name) ? name : 'tables';
  for (const view of views) $(`view-${view}`).hidden = view !== app.view;
  document.body.dataset.view = app.view;                 // (the row of main values is left out where the page shows them itself)
  if (app.view === 'dash') openDash(argument); else closeDash();
  if (app.view === 'autotune') openAutotune(); else closeAutotune();
  for (const link of document.querySelectorAll('.views a')) {
    if (link.dataset.view === app.view) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  }
  if (app.view === 'tables' && app.info && name === 'page') {
    showPage(decodeURIComponent(argument || ''), focus ? Number(focus) : null);
  } else if (app.view === 'tables' && app.info) {
    const listed = app.info.tables;
    const asked = Number(argument);
    const home = argument ? pageOf(asked) : null;
    if (home) {                                          // a table its page draws is looked at there, among the others
      window.location.replace(`#page/${encodeURIComponent(home)}/${asked}`);
      return;
    }
    const parameter = listed.some((one) => one.parameter === asked) ? asked : app.parameter != null ? app.parameter : listed.length ? listed[0].parameter : null;
    if (parameter == null) { app.table = null; renderTable(); }
    else if (parameter !== app.parameter || !app.table) showTable(parameter);
    else measureGrid();
  }
  if (app.view === 'live') {
    const channel = argument ? app.channels.get(Number(argument)) : null;
    if (channel) {                                       // sent here by a search: all the values, that one brought into
      const sent = app.info && app.info.watching.some((watched) => watched.id === channel.id);       // sight and ringed,
      $('live-search').value = '';                       // or the list to ask the ECU for it
      buildTiles();
      if (sent) spotlight(channel.id); else openPicker(channel.label);
    }
    paintTiles(true);
  }
  if (app.view === 'logs') { openLogs(argument ? decodeURIComponent(argument) : null); openEcuLogs(); }
  if (app.view === 'scope') openScope();
  if (app.view === 'io') openIo(); else closeIo();
}

export function themeChanged() {
  $('theme').textContent = isDark() ? t('Light') : t('Dark');
  readColours();
  if (app.entry != null || app.table) redraw();
  if (app.view === 'live') paintTiles(true);
  if (app.view === 'autotune') paintAutotune(true);
  drawStrips();
}

export async function start() {
  // the language first, before anything is drawn: the one chosen in the preferences, else the system's
  // (not waited for long: a browser asking whether this page, served from the web, may reach this computer holds it)
  const asked = api('/api/prefs').then((prefs) => prefs.language, () => 'auto');
  const language = await Promise.race([asked, new Promise((done) => { setTimeout(() => done('auto'), 700); })]);
  // and the page's face, so that what is drawn on a canvas is drawn in it from the first
  await Promise.all([useLanguage(choose(language)), document.fonts.load(`13px ${FONT}`).catch(() => null)]);
  const theme = store.get('fttune-theme');
  if (theme === 'light' || theme === 'dark') document.documentElement.dataset.theme = theme;
  app.swapped = store.get('fttune-swapped') === '1';
  try {
    const kept = JSON.parse(store.get('fttune-table-views') || '[]').filter((view) => ['grid', 'lines', 'surface'].includes(view));
    if (kept.length) app.views = new Set(kept);
    if (app.views.has('lines') && app.views.has('surface')) app.views.delete('surface');   // never both charts at once
  } catch { /* start with the grid alone */ }
  try { app.closedGroups = new Set(JSON.parse(store.get('fttune-closed-menus') || '[]')); } catch { /* start with all open */ }
  if (/^\d+px$/.test(store.get('fttune-sidebar') || '')) document.documentElement.style.setProperty('--sidebar', store.get('fttune-sidebar'));
  themeChanged();

  $('theme').addEventListener('click', () => {
    const next = isDark() ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    store.set('fttune-theme', next);
    themeChanged();
  });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', themeChanged);
  window.addEventListener('hashchange', route);
  window.addEventListener('resize', () => {
    if (app.entry != null && app.cards.size) redraw();       // the tables of a page: each drawn to its new width
    else if (app.table && (app.on.lines || app.on.surface)) renderTable(); else { fitColumns(); fitRows(); measureGrid(); }
    if (app.view === 'logs' && logs.summary) fetchLogSeries();
  });
  wireLogs();
  wireTunePanel();
  wireComputed();
  wireEcuLogs();

  $('table-search').addEventListener('input', buildTableList);
  // in a narrow window the list of tables is what the search field opens, over the table (see the style sheet)
  const side = document.querySelector('#view-tables .sidebar');
  $('table-search').addEventListener('focus', () => side.classList.add('open'));
  $('table-list').addEventListener('click', (event) => { if (event.target.closest('button[data-parameter], button[data-page], a')) side.classList.remove('open'); });
  document.addEventListener('mousedown', (event) => { if (!event.target.closest('#view-tables .sidebar')) side.classList.remove('open'); });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') side.classList.remove('open'); });
  $('table-list').addEventListener('click', (event) => {
    const table = event.target.closest('button[data-parameter]');
    if (table) { window.location.hash = `#tables/${table.dataset.parameter}`; return; }
    const page = event.target.closest('button[data-page]');
    if (page) { window.location.hash = `#page/${encodeURIComponent(page.dataset.page)}`; return; }
    const fold = event.target.closest('button[data-fold]');
    if (fold) {
      if (!app.openBundles.delete(fold.dataset.fold)) app.openBundles.add(fold.dataset.fold);
      buildTableList();
      return;
    }
    const group = event.target.closest('button[data-group]');
    if (!group) return;
    if (!app.closedGroups.delete(group.dataset.group)) app.closedGroups.add(group.dataset.group);
    store.set('fttune-closed-menus', JSON.stringify([...app.closedGroups]));
    buildTableList();
  });
  $('table-help').addEventListener('toggle', async () => {
    const note = $('table-help'), box = note.querySelector('div');
    if (!note.open || box.innerHTML) return;
    try {
      const page = await api(`/api/page?entry=${encodeURIComponent(note.dataset.item)}`);
      box.innerHTML = page.help ? helpHtml(page.help) : `<p>${t('There is no help for this yet.')}</p>`;
    } catch { box.innerHTML = `<p>${t('The help text could not be fetched.')}</p>`; }
  });
  for (const handle of document.querySelectorAll('.resizer')) {
    handle.addEventListener('mousedown', (event) => {
      event.preventDefault();
      handle.classList.add('dragging');
      const move = (moved) => document.documentElement.style.setProperty('--sidebar', `${Math.min(640, Math.max(190, moved.clientX))}px`);
      const up = () => {
        handle.classList.remove('dragging');
        window.removeEventListener('mousemove', move);
        window.removeEventListener('mouseup', up);
        store.set('fttune-sidebar', document.documentElement.style.getPropertyValue('--sidebar'));
        window.dispatchEvent(new Event('resize'));      // what is drawn to measure is drawn again
      };
      window.addEventListener('mousemove', move);
      window.addEventListener('mouseup', up);
    });
  }
  $('grid').addEventListener('dblclick', (event) => {       // a cell is changed by double-clicking it
    const cell = event.target.closest('td[data-r][data-c]');
    if (!cell || !app.table || !canChange() || cell.querySelector('input')) return;
    const r = Number(cell.dataset.r), c = Number(cell.dataset.c), swapped = app.swapped && app.table.rows.length > 1;
    const was = cell.textContent, typed = was.replace('\u2212', '-').replace(/,/g, '');
    hideTooltip();
    cell.innerHTML = `<input value="${esc(typed)}" aria-label="${esc(t('New value'))}">`;
    const input = cell.querySelector('input');
    input.select();
    let finished = false;
    const done = async (keep) => {
      if (finished) return;
      finished = true;
      const value = Number(input.value);
      if (keep && input.value.trim() !== '' && input.value.trim() !== typed && !Number.isNaN(value) &&
          await sendEdit('cell', { parameter: app.table.parameter, row: swapped ? c : r, column: swapped ? r : c, value })) { await afterEdit(); return; }
      cell.textContent = was;
    };
    input.addEventListener('keydown', (key) => {
      if (key.key !== 'Enter' && key.key !== 'Escape') return;
      key.stopPropagation();                              // not the table's own Escape, which lets go of the chosen cells
      done(key.key === 'Enter');
    });
    input.addEventListener('blur', () => done(true));
  });
  $('table-view').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-mode]');
    if (!button) return;
    const view = button.dataset.mode;                  // each button switches one view on or off; one always stays on
    if (app.views.has(view)) {
      if (app.views.size > 1) app.views.delete(view);
    } else {
      if (view !== 'grid') { app.views.delete('lines'); app.views.delete('surface'); }      // one chart at a time
      app.views.add(view);
    }
    store.set('fttune-table-views', JSON.stringify([...app.views]));
    redraw();
  });
  $('tune-close').addEventListener('click', () => menuAct('close-tune'));
  $('divider').addEventListener('mousedown', (event) => {      // drag the line between table and chart
    event.preventDefault();
    const divider = $('divider'), panes = $('panes');
    divider.classList.add('dragging');
    const move = (moved) => {
      const box = panes.getBoundingClientRect();
      const share = Math.min(80, Math.max(30, (moved.clientX - box.left) / box.width * 100));
      panes.style.setProperty('--split', `${share.toFixed(1)}%`);
      renderTable();
    };
    const up = () => {
      divider.classList.remove('dragging');
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
      store.set('fttune-split', panes.style.getPropertyValue('--split'));
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  });
  if (/^\d+(\.\d+)?%$/.test(store.get('fttune-split') || '')) $('panes').style.setProperty('--split', store.get('fttune-split'));
  const canvas = $('surface');
  canvas.addEventListener('mousedown', (event) => {
    surface.drag = { x: event.clientX, y: event.clientY, yaw: surface.yaw, pitch: surface.pitch };
    event.preventDefault();
  });
  window.addEventListener('mousemove', (event) => {
    if (!surface.drag) return;
    surface.yaw = surface.drag.yaw + (event.clientX - surface.drag.x) * 0.008;
    surface.pitch = Math.min(1.45, Math.max(0.12, surface.drag.pitch + (event.clientY - surface.drag.y) * 0.006));
    drawSurface();
  });
  window.addEventListener('mouseup', () => { surface.drag = null; });
  $('table-list').addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    const buttons = [...$('table-list').querySelectorAll('button')];
    const next = buttons[buttons.indexOf(document.activeElement) + (event.key === 'ArrowDown' ? 1 : -1)];
    if (!next) return;
    event.preventDefault();
    next.focus();
    if (next.dataset.parameter) window.location.hash = `#tables/${next.dataset.parameter}`;
    else if (next.dataset.page) window.location.hash = `#page/${encodeURIComponent(next.dataset.page)}`;
  });
  $('table-swap').addEventListener('click', () => {
    app.swapped = !app.swapped;
    store.set('fttune-swapped', app.swapped ? '1' : '0');
    redraw();
  });
  $('table-reload').addEventListener('click', () => (app.entry != null ? showPage(app.entry, null, true) : showTable(app.parameter, true)));
  for (const id of ['grid', 'curve']) {
    $(id).addEventListener('mousemove', showTooltip);
    $(id).addEventListener('mouseleave', hideTooltip);
  }

  $('live-search').addEventListener('input', buildTiles);
  $('live-add').addEventListener('click', () => openPicker());
  wireSpot();
  wirePick();
  wirePages();
  wireTips();
  wireDialogs();
  wireDifferences();
  wireScope();
  wireIo();
  wireLive();
  wireMenu();
  wireSend();
  wireDash();
  wireAutotune();
  wireAway();
  wireReport();
  $('picker-close').addEventListener('click', () => { $('picker').hidden = true; });
  $('picker-search').addEventListener('input', renderPicker);
  $('picker-list').addEventListener('change', pickerChanged);
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') $('picker').hidden = true; });
  $('debug').closest('details').addEventListener('toggle', renderDebug);

  // fttune not answering at once: what lies over the page says how to start it, instead of an empty page
  const slow = setTimeout(() => { app.slow = true; renderAway(); }, 600);
  await refresh();
  clearTimeout(slow);
  if (!app.info) route();
  listen();
  setInterval(refresh, 2000);
  requestAnimationFrame(paint);
}

start();
