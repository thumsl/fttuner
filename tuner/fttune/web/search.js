// fttune, part of the page
// Search everything, and the filter the lists share.

import { $, api, app, esc, prefs } from './core.js';
import { t } from './i18n.js';
import { route } from './app.js';
import { menuAct } from './menu.js';

// all: everything found is shown, not only the best (pressed "Show all"); more: how many were not shown
export const spot = { results: [], at: 0, asked: 0, all: false, more: 0 };

// what kind of thing each result is, as its tag says it (said when shown, so that it is in the page's language)
export const SPOT_KINDS = {
  get page() { return t('page'); }, get feature() { return t('page'); }, get table() { return t('table'); },
  get setting() { return t('setting'); }, get channel() { return t('live value'); }, get log() { return t('log'); },
  get view() { return t('view'); }, get menu() { return t('menu'); },
};

// the entries of the menu that the search opens: those that open something, not those that change the tune or put it back
const OPENS = ['open-tune', 'open-log', 'save', 'check', 'changes', 'send', 'agent', 'prefs'];

// what each view shows, of what the search finds: asked from a view, that comes first, then a few of the rest
const TUNE = ['page', 'feature', 'table', 'setting'];
const HERE = { tables: TUNE, autotune: TUNE, live: ['channel'], dash: ['channel'], logs: ['log'] };
const here = () => HERE[app.view] || [];

/** The words of a text the way the program looks for them (finding.py): lower case, letters and digits. */
export const wordsOf = (text) => text.toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '').match(/[a-z0-9]+/g) || [];

const runTogether = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, '');

/** Whether every word of a filter is found in the texts, also inside one of FT Manager's names run together
 *  ("fastdecay" in InjFastDecayPulse); a flag such as "extra" or "off" counts as a word too. */
export function matches(filter, texts, flags = []) {
  const all = texts.join(' ').toLowerCase(), runs = texts.map(runTogether);
  return filter.toLowerCase().split(/\s+/).every((word) => !word || all.includes(word) || flags.includes(word) ||
    (runTogether(word).length >= 3 && runs.some((run) => run.includes(runTogether(word)))));
}

/** What a name scores for some words, as the program scores a thing's name (finding.py); 0 if a word is not in it. */
function nameScore(words, title) {
  const said = ` ${wordsOf(title).join(' ')} `, phrase = words.join(' ');
  let score = 0;
  for (const word of words) {
    const fit = said.includes(` ${word} `) ? 100 : said.includes(` ${word}`) ? 80 : word.length >= 3 && said.includes(word) ? 50 : 0;
    if (!fit) return 0;
    score += fit;
  }
  const name = said.trim();
  return score + (name === phrase ? 60 : name.startsWith(phrase) ? 40 : words.length > 1 && said.includes(` ${phrase}`) ? 25 : 0);
}

// What a view is found by beside its name: the words of what it is for, as someone looking for it would type them
// (said when asked, so that they are in the page's language).
const ALSO = {
  get io() { return t('test tests testing outputs inputs injectors coils fans pumps relays solenoids harness wiring pins wires voltages diagnostic panel'); },
};

/** The page's own views and the entries of the menu that can be used now, found by their names; a view by the
 *  words of what it is for too, a little behind what is called so. */
function ownFound(words) {
  const own = [...document.querySelectorAll('.views a[data-view]')].map((link) => ({
    kind: 'view', title: link.textContent.trim(), detail: link.dataset.tip || link.title || t('In the top row'), go: link.getAttribute('href'),
    also: ALSO[link.dataset.view] || '' }));
  for (const entry of $('menu-list').querySelectorAll('[data-act]')) {
    if (!OPENS.includes(entry.dataset.act) || entry.disabled || entry.hidden) continue;
    const title = [...entry.childNodes].filter((node) => node.nodeType === Node.TEXT_NODE).map((node) => node.textContent).join('').trim();
    own.push({ kind: 'menu', title, detail: entry.dataset.tip || entry.title || t('In the menu'), act: entry.dataset.act });
  }
  return own.map((thing) => ({ ...thing, score: Math.max(nameScore(words, thing.title), thing.also ? nameScore(words, thing.also) - 10 : 0) }))
    .filter((thing) => thing.score > 0);
}

/** A text with the words searched for marked: at the start of a word, or anywhere for three letters or more
 *  (one of FT Manager's names is found by a piece of it). */
function marked(text, words) {
  const low = text.toLowerCase(), spans = [];
  if (low.length !== text.length) return esc(text);
  for (const word of words) {
    for (let at = low.indexOf(word); at >= 0; at = low.indexOf(word, at + 1)) {
      const starts = at === 0 || !/[a-z0-9]/.test(low[at - 1]) || /[a-z][A-Z]/.test(text.slice(at - 1, at + 1));
      if (starts || word.length >= 3) spans.push([at, at + word.length]);
    }
  }
  spans.sort((a, b) => a[0] - b[0]);
  let html = '', from = 0;
  for (const [start, end] of spans) {
    if (end <= from) continue;
    html += `${esc(text.slice(from, Math.max(start, from)))}<mark>${esc(text.slice(Math.max(start, from), end))}</mark>`;
    from = end;
  }
  return html + esc(text.slice(from));
}

/** What was found, with ``at`` the one chosen (after "Show all": the first of those it added). */
export function renderSpot(answer = { results: [] }, at = 0) {
  const words = wordsOf($('spot-input').value), kinds = here();
  // what the view on show shows first: the program puts it first (its answer then says "here"); one older than this
  // page does not, and what it found is put in that order here
  spot.results = kinds.length && !answer.here ? [...answer.results.filter((result) => kinds.includes(result.kind)),
    ...answer.results.filter((result) => !kinds.includes(result.kind))] : [...answer.results];
  // the views and the menu, which every view has, among what the view on show has: each before the first of those
  // that scores less, else after them (among all of it where the view has none); what the program put in its order
  // stays in it
  const mine = spot.results.findIndex((result) => !kinds.includes(result.kind));
  const reach = kinds.length && mine !== 0 ? (mine < 0 ? spot.results.length : mine) : spot.results.length;
  let inserted = 0;
  for (const own of words.length ? ownFound(words) : []) {
    const before = spot.results.slice(0, reach + inserted).findIndex((result) => (result.score || 0) < own.score);
    spot.results.splice(before < 0 ? reach + inserted : before, 0, own);
    inserted += 1;
  }
  spot.more = answer.more || 0;
  spot.at = Math.min(at, Math.max(0, spot.results.length - 1));
  const offToo = prefs().show_off, off = answer.off || 0;
  const nothing = !words.length
    ? t('Pages, tables, settings, live values, logs and the menu: by their names, by FT Manager’s own names for them (such as InjFastDecayPulse or Config/IdleIgnMin) and by what FT Manager’s help says.')
    : offToo ? t('Nothing found.') : !off ? t('Nothing found among what is in use in this tune.')
      : off === 1 ? t('Nothing in use in this tune. {count} found among what is off: the preferences can list it.', { count: off })
        : t('Nothing in use in this tune. {count} found among what is off: the preferences can list them.', { count: off });
  $('spot-hint').textContent = `${t('↑ ↓ to move · Enter to open · Esc to close')} · ${offToo ? t('what is off is found too, and marked')
    : off === 1 ? t('{count} found is off in this tune and left out (see Preferences)', { count: off })
      : off ? t('{count} found are off in this tune and left out (see Preferences)', { count: off }) : t('what is off in this tune is left out (see Preferences)')}`;
  const rows = spot.results.map((result, i) => `<button type="button" data-at="${i}"${i === spot.at ? ' aria-current="true"' : ''}${result.off ? ' class="unused"' : ''}>` +
    `<span class="what">${marked(result.title, words)}<span class="tag">${SPOT_KINDS[result.kind] || esc(result.kind)}</span>${result.off ? `<span class="tag off">${t('off')}</span>` : ''}</span>` +
    `<span class="detail">${marked(result.detail, words)}</span></button>`);
  if (spot.more) rows.push(`<button type="button" class="more" data-at="${rows.length}">${t('Show all {count}', { count: spot.results.length + spot.more })}</button>`);
  $('spot-results').innerHTML = rows.join('') || `<p class="none">${nothing}</p>`;
  if (spot.at) $('spot-results').querySelector('[aria-current]').scrollIntoView({ block: 'nearest' });
}

export async function askSpot(at = 0) {
  const asked = spot.asked += 1, query = $('spot-input').value.trim();
  if (!query) { renderSpot(); return; }
  try {
    const kinds = here().filter((kind) => kind !== 'feature');
    const answer = await api(`/api/search?q=${encodeURIComponent(query)}${spot.all ? '&limit=200' : ''}${kinds.length ? `&here=${kinds.join(',')}` : ''}`);
    if (asked === spot.asked) renderSpot(answer, at);
  } catch { /* what is shown stays */ }
}

export function openSpot() {
  $('spot').hidden = false;
  $('spot-input').value = '';
  spot.all = false;
  renderSpot();
  $('spot-input').focus();
}

export function goSpot(index) {
  if (index === spot.results.length && spot.more) {      // "Show all": the rest follow what is shown, the best first
    spot.all = true;
    askSpot(index);
    $('spot-input').focus();
    return;
  }
  const result = spot.results[index];
  if (!result) return;
  $('spot').hidden = true;
  if (result.act) menuAct(result.act);
  else if (window.location.hash === result.go) route(); else window.location.hash = result.go;
}

export function wireSpot() {
  $('spot-open').addEventListener('click', openSpot);
  $('spot-input').addEventListener('input', () => { spot.all = false; askSpot(); });
  $('spot-input').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { goSpot(spot.at); return; }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    const buttons = [...$('spot-results').querySelectorAll('button')];
    if (!buttons.length) return;
    buttons[spot.at].removeAttribute('aria-current');
    spot.at = (spot.at + (event.key === 'ArrowDown' ? 1 : buttons.length - 1)) % buttons.length;
    buttons[spot.at].setAttribute('aria-current', 'true');
    buttons[spot.at].scrollIntoView({ block: 'nearest' });
  });
  $('spot-results').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-at]');
    if (button) goSpot(Number(button.dataset.at));
  });
  $('spot').addEventListener('mousedown', (event) => { if (event.target === $('spot')) $('spot').hidden = true; });
  document.addEventListener('keydown', (event) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if ((event.key === 'k' && (event.metaKey || event.ctrlKey)) || (event.key === '/' && !typing)) {
      event.preventDefault();
      openSpot();
    } else if (event.key === 'Escape') {
      $('spot').hidden = true;
    }
  });
}
