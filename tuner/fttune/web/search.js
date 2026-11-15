// fttune, part of the page
// Search everything, and the filter the lists share.

import { $, api, esc, prefs } from './core.js';
import { route } from './app.js';

export const spot = { results: [], at: 0, asked: 0 };

export const SPOT_KINDS = { page: 'page', feature: 'page', table: 'table', setting: 'setting', channel: 'live value', log: 'log' };

/** Whether every word of a filter is found in the texts; a flag such as "extra" or "off" counts as a word too. */
export function matches(filter, texts, flags = []) {
  const all = texts.join(' ').toLowerCase();
  return filter.split(/\s+/).every((word) => !word || all.includes(word) || flags.includes(word));
}

export function renderSpot(results) {
  spot.results = results;
  spot.at = 0;
  const offToo = prefs().show_off;
  const nothing = $('spot-input').value.trim() ? `Nothing found${offToo ? '' : ' among what is in use in this tune'}.`
    : 'Tables, pages, settings, live values, logs, and what FT Manager’s help says about them.';
  $('spot-hint').textContent = `↑ ↓ to move · Enter to open · Esc to close${offToo ? ' · what is off is found too, and marked' : ' · what is off in this tune is left out (see Preferences)'}`;
  $('spot-results').innerHTML = results.map((result, i) => `<button type="button" data-at="${i}"${i === 0 ? ' aria-current="true"' : ''}${result.off ? ' class="unused"' : ''}>` +
    `<span class="what">${esc(result.title)}<span class="tag">${SPOT_KINDS[result.kind] || esc(result.kind)}</span>${result.off ? '<span class="tag off">off</span>' : ''}</span>` +
    `<span class="detail">${esc(result.detail)}</span></button>`).join('') || `<p class="none">${nothing}</p>`;
}

export async function askSpot() {
  const asked = spot.asked += 1, query = $('spot-input').value.trim();
  if (!query) { renderSpot([]); return; }
  try {
    const answer = await api(`/api/search?q=${encodeURIComponent(query)}`);
    if (asked === spot.asked) renderSpot(answer.results);
  } catch { /* what is shown stays */ }
}

export function openSpot() {
  $('spot').hidden = false;
  $('spot-input').value = '';
  renderSpot([]);
  $('spot-input').focus();
}

export function goSpot(index) {
  const result = spot.results[index];
  if (!result) return;
  $('spot').hidden = true;
  if (window.location.hash === result.go) route(); else window.location.hash = result.go;
}

export function wireSpot() {
  $('spot-open').addEventListener('click', openSpot);
  $('spot-input').addEventListener('input', askSpot);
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
