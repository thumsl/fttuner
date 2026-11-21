// fttune, part of the page
// The channels worked out from a log's (computed.py): a person's own, each written as a formula in a sheet over the
// page, with the log's channels offered as a name is typed between brackets and what it gives over the log on show
// said as it is typed; and the settings of the estimate of power, in another sheet, each taking effect at once.

import { $, app, esc, fmt, post, prefs } from './core.js';
import { t } from './i18n.js';
import { closeSheet, openUnits, sheetKind, showSheet } from './dialogs.js';
import { notify } from './menu.js';
import { logs, openLog, remember } from './logs.js';
import { matches } from './search.js';

const OFFERED = 6;                      // channels offered at most while a name is typed between brackets
const formula = { id: null, sure: false, asked: 0, timer: 0, offered: [], chosen: 0 };

const said = (error) => (/[.!?]$/.test(error.message) ? error.message : `${error.message}.`);
const mine = () => prefs().computed_channels || [];

// ---- a channel of one's own, from a formula ------------------------------------------------------------------------

/** The sheet for a person's channel: a new one, or the one numbered ``id`` to change or delete. */
export function openFormula(id = null) {
  if (!logs.summary) return;
  const kept = id == null ? null : mine().find((entry) => entry.id === id) || null;
  Object.assign(formula, { id: kept ? kept.id : null, sure: false, offered: [], chosen: 0 });
  const decimals = kept ? kept.decimals : 2;
  const body = `<div class="formula">
    <label class="f-row"><span>${t('Name')}</span><input id="f-name" maxlength="40" spellcheck="false" autocomplete="off" value="${esc(kept ? kept.name : '')}"></label>
    <div class="f-pair">
      <label class="f-row"><span>${t('Unit')}</span><input id="f-unit" maxlength="12" spellcheck="false" autocomplete="off" value="${esc(kept ? kept.unit : '')}"></label>
      <div class="f-row"><span>${t('Decimals')}</span><span class="seg" id="f-decimals">${[0, 1, 2, 3, 4].map((n) =>
        `<button type="button" data-decimals="${n}" aria-pressed="${n === decimals}">${n}</button>`).join('')}</span></div>
    </div>
    <label class="f-row f-text"><span>${t('Formula')}</span><textarea id="f-formula" rows="3" spellcheck="false" autocomplete="off" ` +
      `placeholder="[Fuel pressure] - [MAP]">${esc(kept ? kept.formula : '')}</textarea></label>
    <div class="f-offer" id="f-offer" role="listbox" aria-label="${esc(t('Channels of this log'))}"></div>
    <p class="f-said" id="f-said" role="status"></p>
    <p class="why">${esc(t('A channel goes between brackets, by its name in any language or its key. Then + - * / ^ and round brackets, numbers with a point, comparisons (< > == and, or, not give 1 or 0), and abs, min, max, avg, sqrt, log, exp, round and if(condition, then, else). It may use the computed channels listed before it.'))}</p>
  </div>`;
  const actions = `${kept ? `<button type="button" class="ghost f-drop" data-formula-drop="1">${t('Delete')}</button>` : ''}` +
    `<span class="f-grow"></span><button type="button" class="ghost" data-close="1">${t('Cancel')}</button>` +
    `<button type="button" class="primary" data-formula-save="1">${kept ? t('Save the channel') : t('Add the channel')}</button>`;
  showSheet('formula', kept ? kept.name : t('New channel'), body, actions);
  offer();
  checkSoon(0);
  $(kept ? 'f-formula' : 'f-name').focus();
}

/** The name being typed between brackets before the caret, and where its bracket is; or null. */
function typing() {
  const box = $('f-formula'), before = box.value.slice(0, box.selectionStart), open = before.lastIndexOf('[');
  if (open < 0 || before.lastIndexOf(']') > open || box.selectionStart !== box.selectionEnd) return null;
  return { from: open, words: before.slice(open + 1) };
}

/** The log's channels whose names fit what is typed between brackets, under the box (its room kept, so nothing moves). */
function offer() {
  const box = $('f-offer');
  if (!box) return;
  const now = typing();
  const usable = logs.summary.channels.filter((channel) => channel.samples && !(channel.computed === 'custom' && formula.id != null && channel.id >= formula.id));
  formula.offered = now ? usable.filter((channel) => matches(now.words.trim(), [channel.label, channel.key, ...(channel.names || [])])).slice(0, OFFERED) : [];
  formula.chosen = Math.min(formula.chosen, Math.max(0, formula.offered.length - 1));
  box.innerHTML = formula.offered.length ? formula.offered.map((channel, at) => `<button type="button" role="option" data-offer="${at}" ` +
    `aria-selected="${at === formula.chosen}"><span class="name">${esc(channel.label)}</span><span class="more">${esc(channel.unit || '')}</span></button>`).join('')
    : `<p class="quiet">${now ? t('No channel of this log fits that name.') : t('Type [ to name a channel: those of this log are offered here.')}</p>`;
}

/** The channel offered at ``at`` written into the formula in place of the name being typed, between its brackets. */
function take(at) {
  const channel = formula.offered[at], now = typing(), box = $('f-formula');
  if (!channel || !now) return;
  const after = box.value.slice(box.selectionStart).replace(/^[^\]\[]*\]/, '');      // a closing bracket typed already goes
  box.value = `${box.value.slice(0, now.from)}[${channel.label}]${after}`;
  const caret = now.from + channel.label.length + 2;
  box.setSelectionRange(caret, caret);
  box.focus();
  formula.chosen = 0;
  offer();
  checkSoon();
}

function sayFormula(text, kind = '') {
  const line = $('f-said');
  if (!line) return;
  line.textContent = text;
  line.dataset.kind = kind;
}

/** What the formula gives over the log on show, said under it a moment after the last key. */
function checkSoon(wait = 300) {
  clearTimeout(formula.timer);
  formula.timer = setTimeout(async () => {
    const text = $('f-formula') ? $('f-formula').value.trim() : '';
    const asked = formula.asked += 1;
    if (!text) { sayFormula(''); return; }
    let answer;
    try {
      answer = await post('/api/log/formula', { file: logs.file, formula: text, id: formula.id });
    } catch (error) {
      if (asked === formula.asked) sayFormula(said(error), 'bad');
      return;
    }
    if (asked !== formula.asked || sheetKind() !== 'formula') return;
    const unit = $('f-unit').value.trim(), decimals = Number(pressedDecimals());
    if (answer.missing) sayFormula(t('This log has no channel {names}: it shows in logs that have them.', { names: answer.missing.map((name) => `[${name}]`).join(', ') }), 'warn');
    else if (!answer.samples) sayFormula(t('It gives no number anywhere in this log: a division by 0, or lambda not read.'), 'warn');
    else sayFormula(t('Over this log: {low} to {high}', { low: fmt(answer.min, decimals), high: `${fmt(answer.max, decimals)}${unit ? ` ${unit}` : ''}` }));
  }, wait);
}

const pressedDecimals = () => ($('f-decimals').querySelector('[aria-pressed="true"]') || { dataset: { decimals: 2 } }).dataset.decimals;

/** The log on show read again with the channels worked out anew, keeping what it shows (and ``tick``, if it has it). */
async function again(tick = null) {
  if (!logs.file) return;
  if (tick != null && !logs.picked.includes(tick)) logs.picked = [...logs.picked, tick];
  await openLog(logs.file, { again: true });
  if (tick != null) remember();
}

async function saveFormula() {
  const channel = { id: formula.id, name: $('f-name').value.trim(), unit: $('f-unit').value.trim(), formula: $('f-formula').value.trim(),
    decimals: Number(pressedDecimals()) };
  let kept;
  try {
    kept = await post('/api/log/computed', { channel });
  } catch (error) {
    sayFormula(said(error), 'bad');
    return;
  }
  const before = new Set(mine().map((entry) => entry.id));
  if (app.info) app.info.prefs = { ...app.info.prefs, computed_channels: kept };
  const added = kept.find((entry) => !before.has(entry.id));
  closeSheet();
  await again(added ? added.id : null);
}

async function dropFormula() {
  if (!formula.sure) {                                // gone for every log: it asks once more, in place
    formula.sure = true;
    const button = $('sheet-actions').querySelector('[data-formula-drop]');
    if (button) button.textContent = t('Delete it from every log');
    return;
  }
  try {
    const kept = await post('/api/log/computed', { drop: formula.id });
    if (app.info) app.info.prefs = { ...app.info.prefs, computed_channels: kept };
  } catch (error) {
    sayFormula(said(error), 'bad');
    return;
  }
  closeSheet();
  await again();
}

// ---- the settings of the estimate of power ----------------------------------------------------------------------

const FUELS = () => [['Gasoline', t('Gasoline')], ['GasolineVP', t('Race gasoline')], ['E85', 'E85'], ['Ethanol', t('Ethanol')], ['Methanol', t('Methanol')]];

/** The settings, in blocks: [key, name, unit, what it does, kind ('fuel', or a number: 'worked' where empty is worked
 *  out from the fuel)]. The units it is shown in are the page's, in the preferences. */
const ESTIMATE = () => [
  { title: t('Engine'), rows: [
    ['fuel', t('Fuel'), '', t('Sets the stoichiometric ratio, the energy of the fuel, and the values worked out below. “Same as the tune” is the fuel type set in the tune.'), 'fuel'],
    ['compression', t('Compression ratio'), ':1', t('With the fuel it gives the BSFC when none is set: the higher, the more of the fuel’s energy the engine turns into work.'), 'number'],
    ['bsfc', t('BSFC'), 'lb/hp·h', t('Fuel per power at the best-power mixture and best timing. From a dyno if you have one: it scales the whole estimate. Left blank, it is worked out from the fuel and the compression ratio.'), 'worked'],
    ['best_lambda', t('Best-power lambda'), 'λ', t('The mixture of most power from the same air: fuel richer than it makes no more power, leaner makes less. Left blank, the usual one for the fuel.'), 'worked'],
  ] },
  { title: t('Timing'), rows: [
    ['best_timing', t('Best timing at full load'), '°', t('The timing of most torque without boost, above 4,000 rpm. Retarded from best, torque falls by about 4 % at 10° and 16 % at 20°. Left blank, the usual one for the fuel.'), 'worked'],
    ['less_per_bar', t('Less per bar of boost'), '°/bar', t('How much the best timing comes down per bar of boost. Left blank, the usual one for the fuel.'), 'worked'],
  ] },
  { title: t('At the wheels'), rows: [
    ['drivetrain_loss', t('Drivetrain loss'), '%', t('Of crank power, lost before the wheels: gearbox, differential and tyres. From about 10 % to over 25 %.'), 'number'],
  ] },
];

const shown = (value, digits = 3) => (value == null ? '' : String(Number(Number(value).toFixed(digits))));

/** One setting on one line, as autotune's settings are laid out: its name and ⓘ, then its box, list or buttons. */
function estimateRow([key, label, unit, more, kind], settings, use) {
  let field;
  if (kind === 'fuel') {
    const told = use.fuel_from === 'tune' ? FUELS().find(([value]) => value === use.fuel) : null;
    const own = [['tune', told ? t('Same as the tune ({fuel})', { fuel: told[1] }) : t('Same as the tune')], ...FUELS()];
    field = `<select class="at-choice" data-est="fuel" aria-label="${esc(label)}">${own.map(([value, name]) =>
      `<option value="${value}"${settings.fuel === value ? ' selected' : ''}>${esc(name)}</option>`).join('')}</select>`;
  } else {
    const worked = kind === 'worked' ? shown(use[key]) : '';
    field = `<input class="num at-box" data-est="${key}" data-kind="${kind}" inputmode="decimal" autocomplete="off" spellcheck="false" ` +
      `value="${esc(shown(settings[key]))}" placeholder="${esc(worked)}" aria-label="${esc(label)}"><span class="unit">${esc(unit)}</span>`;
  }
  return `<div class="at-row"><span class="at-name"><span>${esc(label)}</span><button type="button" class="info" data-tip="${esc(more)}" ` +
    `aria-label="${esc(more)}">i</button></span><span class="at-field">${field}</span></div>`;
}

/** What the estimate works with for the log on show, in a line: the fuel, its efficiency and BSFC, and the fuel flow. */
function facts(use) {
  const fuel = (FUELS().find(([value]) => value === use.fuel) || [use.fuel, use.fuel])[1];
  return [use.fuel_from === 'tune' ? t('{fuel}, from the tune', { fuel }) : use.fuel_from === 'guess' ? t('{fuel}: the log holds no tune to say', { fuel }) : fuel,
    t('stoichiometric {ratio}', { ratio: fmt(use.stoich, 2) }),
    t('brake efficiency {percent} %', { percent: fmt(use.efficiency * 100, 1) }),
    t('BSFC {bsfc} lb/hp·h at λ {lambda}', { bsfc: fmt(use.bsfc, 3), lambda: fmt(use.best_lambda, 2) }),
    use.fuel_flow === 'duty' ? t('fuel from the injectors’ total flow and duty cycle') : t('fuel from the ECU’s fuel flow'),
    use.dead_time_ms ? t('less the dead time of {ms} ms', { ms: fmt(use.dead_time_ms, 2) }) : t('dead time not known: whole pulses counted'),
  ].join(' · ');
}

export function openEstimate() {
  const use = logs.summary && logs.summary.estimate;
  if (!use) return;
  const settings = prefs().power_estimate || {};
  const card = (block) => `<section class="at-block"><h3>${esc(block.title)}</h3>${block.rows.map((row) => estimateRow(row, settings, use)).join('')}</section>`;
  const [engine, timing, output] = ESTIMATE();
  const body = `<p class="sheet-lead">${t('Power from the fuel the injectors sent, the lambda it burnt at and the ignition timing, against their best. A change takes effect at once and is kept on this computer. A box left blank uses the value in grey, worked out from the fuel.')}</p>` +
    `<p class="why est-facts" id="est-facts">${esc(facts(use))}</p>` +
    `<div class="at-blocks"><div>${card(engine)}</div><div>${card(timing)}${card(output)}</div></div>`;
  showSheet('estimate', t('Power estimate'), body, `<p class="at-sheet-said" id="est-said" role="status"></p>` +
    `<button class="ghost" data-est-units="1" type="button" data-tip="${esc(t('Power, torque and every other value in the units you choose'))}">${t('Units…')}</button>` +
    `<button class="primary" data-close="1" type="button">${t('Done')}</button>`);
}

/** The settings as they now are, into the open sheet (never into the box being typed in). */
function fillEstimate() {
  if (sheetKind() !== 'estimate' || !logs.summary || !logs.summary.estimate) return;
  const settings = prefs().power_estimate || {}, use = logs.summary.estimate;
  for (const box of $('sheet-body').querySelectorAll('input[data-est]')) {
    if (box.dataset.kind === 'worked') box.placeholder = shown(use[box.dataset.est]);
    if (box !== document.activeElement && !box.classList.contains('bad')) box.value = shown(settings[box.dataset.est]);
  }
  $('est-facts').textContent = facts(use);
}

async function setEstimate(changes, box = null) {
  const line = $('est-said');
  try {
    const settings = await post('/api/log/power', { changes });
    if (app.info) app.info.prefs = { ...app.info.prefs, power_estimate: settings };
    if (box) box.classList.remove('bad');
    if (line) line.textContent = '';
  } catch (error) {
    if (box) box.classList.add('bad');
    if (line && sheetKind() === 'estimate') line.textContent = said(error); else notify(said(error));
    return;
  }
  await again();
  fillEstimate();
}

/** A number typed in a box is sent on Enter or on leaving the box, if it changed; empty, what is worked out holds. */
function sendEstimateBox(box) {
  const key = box.dataset.est, raw = box.value.trim().replace(/−/g, '-').replace(',', '.'), settings = prefs().power_estimate || {};
  let value = null;
  if (raw === '') {
    if (box.dataset.kind !== 'worked') { box.value = shown(settings[key]); box.classList.remove('bad'); return; }
  } else {
    value = Number(raw);
    if (!Number.isFinite(value)) { box.classList.add('bad'); $('est-said').textContent = t('{text} is not a number.', { text: box.value.trim() }); return; }
  }
  if (value === (settings[key] ?? null) && !box.classList.contains('bad')) return;
  setEstimate({ [key]: value }, box);
}

// ---- wiring --------------------------------------------------------------------------------------------------------

export function wireComputed() {
  $('log-channels').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-formula], button[data-edit], button[data-estimate]');
    if (!button) return;
    event.preventDefault();                           // (a press on it is not one on the row's tick)
    event.stopPropagation();
    if (button.dataset.estimate) openEstimate();
    else openFormula(button.dataset.edit ? Number(button.dataset.edit) : null);
  });
  const sheet = $('sheet');
  sheet.addEventListener('click', (event) => {
    const kind = sheetKind();
    if (kind === 'formula') {
      const pick = event.target.closest('button[data-offer]'), decimals = event.target.closest('button[data-decimals]');
      if (pick) take(Number(pick.dataset.offer));
      else if (decimals) {
        for (const other of $('f-decimals').children) other.setAttribute('aria-pressed', String(other === decimals));
        checkSoon(0);
      } else if (event.target.closest('[data-formula-save]')) saveFormula();
      else if (event.target.closest('[data-formula-drop]')) dropFormula();
    } else if (kind === 'estimate' && event.target.closest('[data-est-units]')) openUnits();
  });
  sheet.addEventListener('input', (event) => {
    if (sheetKind() !== 'formula') return;
    if (event.target.id === 'f-formula') { formula.chosen = 0; offer(); }
    if (event.target.id === 'f-formula' || event.target.id === 'f-unit') checkSoon();
  });
  sheet.addEventListener('change', (event) => {
    if (sheetKind() !== 'estimate') return;
    const box = event.target.closest('[data-est]');
    if (!box) return;
    if (box.tagName === 'SELECT') setEstimate({ fuel: box.value }); else sendEstimateBox(box);
  });
  sheet.addEventListener('keyup', (event) => {          // the caret moved into or out of brackets
    if (sheetKind() === 'formula' && event.target.id === 'f-formula' && /^(Arrow(Left|Right)|Home|End)$/.test(event.key)) offer();
  });
  sheet.addEventListener('mouseup', (event) => { if (sheetKind() === 'formula' && event.target.id === 'f-formula') offer(); });
  sheet.addEventListener('keydown', (event) => {
    const kind = sheetKind();
    if (kind === 'estimate' && event.key === 'Enter' && event.target.matches('input[data-est]')) { event.preventDefault(); event.target.blur(); return; }
    if (kind !== 'formula') return;
    if (event.target.id === 'f-formula' && formula.offered.length) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        formula.chosen = (formula.chosen + (event.key === 'ArrowDown' ? 1 : -1) + formula.offered.length) % formula.offered.length;
        offer();
        return;
      }
      if (event.key === 'Enter' || event.key === 'Tab') { event.preventDefault(); take(formula.chosen); return; }
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); formula.offered = []; $('f-offer').innerHTML = ''; return; }
    }
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey || event.target.tagName === 'INPUT')) { event.preventDefault(); saveFormula(); }
  });
}
