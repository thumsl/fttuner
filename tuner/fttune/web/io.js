// fttune, part of the page
// The ECU's inputs and outputs as it says them (FT Manager's Diagnostic Panel), and an output held on to try its
// wiring (the Test button of FT Manager's outputs). An output is on only while its button is held: the page asks
// again and again while it is, and says nothing more once it is let go of; the ECU then stops by itself.

import { $, api, app, esc, fmt, ICONS, post, withUnit } from './core.js';
import { t } from './i18n.js';
import { closeSheet, showSheet } from './dialogs.js';
import { shownAs } from './units.js';

const POLL_MS = 250;                    // how often what the ECU says is fetched while this view is on show
const BEAT_MS = 240;                    // FT Manager's own pace of asking while its Test button is held
const SAID_MS = 6000;                   // how long what came of a test stays said
const KINDS = ['injector', 'coil', 'starter', 'nitrous', 'fuel', 'vehicle', 'other'];
const io = {
  state: null,                          // what the app says of the inputs and outputs (/api/io)
  shape: '',                            // what the cards were built from: built again only when that changes
  timer: null, loading: false,
  held: null,                           // the output being held: { number, button, seconds, left }
  said: null,                           // what came of the latest test, and until when it is said: { text, until }
  why: null,                            // why nothing could be fetched
};

// (said when shown, so that they are in the page's language)
const kindName = (kind) => ({
  injector: t('Injectors'), coil: t('Ignition coils'), starter: t('Starter'), nitrous: t('Nitrous'),
  fuel: t('Fuel pumps and valves'), vehicle: t('What holds the car or moves it'), other: t('Everything else'),
}[kind]);
const GROUPS = () => [['blue', t('Blue outputs')], ['gray', t('Gray outputs')], ['yellow', t('Yellow outputs')]];
const pinName = (colour, place) => ({
  blue: t('Blue {n}', { n: place }), gray: t('Gray {n}', { n: place }), yellow: t('Yellow {n}', { n: place }), white: t('White {n}', { n: place }),
}[colour]);
const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });
const seconds = (value) => fmt(value, value < 10 && value % 1 ? 1 : 0);

// ---- fetching -------------------------------------------------------------------------------------------------

async function load() {
  if (io.loading || app.view !== 'io' || document.hidden) return;
  io.loading = true;
  try {
    io.state = await api('/api/io');
    io.why = null;
  } catch (error) {
    io.state = null;
    io.why = error.status === 404 ? t('The fttune running behind this page is older than the page: start it again.') : error.message;
  }
  io.loading = false;
  render();
}

export function openIo() {
  if (!io.timer) io.timer = setInterval(load, POLL_MS);
  load();
}

export function closeIo() {
  if (io.timer) clearInterval(io.timer);
  io.timer = null;
  release();
}

// ---- drawing --------------------------------------------------------------------------------------------------

/** Why an output's button cannot be pressed now, or '' when it can. */
function barred(output) {
  const state = io.state;
  if (!output.can) return output.why || '';
  if (!state.live) return t('With an ECU connected, this switches the output on.');
  if (!state.can) return state.why || '';
  if (!state.armed) return t('Switch “Test outputs” on first.');
  return '';
}

function outputRow(output) {
  const caution = io.state.cautions[output.kind] || '';
  return `<div class="io-row" data-output="${output.number}">
    <span class="io-pin"><i class="io-dot ${output.colour}"></i>${esc(pinName(output.colour, output.place))}</span>
    <span class="io-what" data-tip="${esc(`${output.label}. ${caution}`)}">${esc(output.label)}</span>
    <span class="io-lamp" data-lamp></span>
    <span class="io-act" data-act><button class="io-test" type="button" data-test="${output.number}">${esc(t('Test'))}</button></span>
  </div>`;
}

function inputRow(input) {
  return `<div class="io-row io-in" data-input="${input.number}">
    <span class="io-pin"><i class="io-dot white"></i>${esc(pinName('white', input.number))}</span>
    <span class="io-what" data-tip="${esc(input.label)}">${esc(input.label)}</span>
    <span class="io-volts" data-volts></span>
    <span class="io-value" data-value></span>
    <span class="io-lamp" data-lamp></span>
  </div>`;
}

const card = (title, count, rows, more = '') => `<section class="io-card${more}"><h2>${esc(title)} <span>${count}</span></h2>${rows.join('')}</section>`;

function build() {
  const state = io.state, cards = [];
  for (const [colour, title] of GROUPS()) {
    const rows = state.outputs.filter((output) => output.colour === colour);
    if (rows.length) cards.push(card(title, rows.length, rows.map(outputRow)));
  }
  if (state.inputs.length) cards.push(card(t('White inputs'), state.inputs.length, state.inputs.map(inputRow), ' io-inputs'));
  $('io-cards').innerHTML = cards.join('');
}

/** What an input's channel reads, as the live values give it (the ECU sends only the channels it was asked for). */
function reading(input) {
  const channel = app.channels.get(input.measure), frame = app.frame;
  const value = frame && frame.values ? frame.values[String(input.measure)] : undefined;
  if (!channel || value === undefined || !io.state.live) return '';
  const view = shownAs(channel.unit, app.info && app.info.display);
  return withUnit(fmt(view.value(value), view.decimals(channel.decimals)), view.unit);
}

function lamp(element, kind, tip) {
  if (element.dataset.kind === kind && element.dataset.tip === tip) return;
  element.dataset.kind = kind;
  element.dataset.tip = tip;
  element.innerHTML = kind === 'fault' ? ICONS.warning : '';
}

function paintRows() {
  const state = io.state;
  for (const output of state.outputs) {
    const row = $('io-cards').querySelector(`[data-output="${output.number}"]`);
    if (!row) continue;
    const why = barred(output), button = row.querySelector('[data-test]'), held = io.held && io.held.number === output.number;
    button.disabled = Boolean(why) && !held;
    row.querySelector('[data-act]').dataset.tip = why || t('Hold to switch it on; let go and it stops');
    button.classList.toggle('held', Boolean(held));
    row.classList.toggle('on', Boolean(output.on));
    lamp(row.querySelector('[data-lamp]'), output.fault ? 'fault' : output.on ? 'on' : output.on === false ? 'off' : 'none',
      output.fault ? t('The ECU reports a fault on this output') : output.on ? t('On') : output.on === false ? t('Off') : '');
  }
  for (const input of state.inputs) {
    const row = $('io-cards').querySelector(`[data-input="${input.number}"]`);
    if (!row) continue;
    row.querySelector('[data-volts]').textContent = input.volts == null ? '' : `${fmt(input.volts, 3)} V`;
    row.querySelector('[data-value]').textContent = reading(input);
    const flags = { overflow: t('above its range'), underflow: t('below its range'), wrong_sample: t('a reading it does not trust') };
    const wrong = input.flags.map((flag) => flags[flag]).filter(Boolean).join(', ');
    lamp(row.querySelector('[data-lamp]'), input.state === 'error' || wrong ? 'fault' : input.state === 'ok' ? 'ok' : 'none',
      input.state === 'error' || wrong ? t('The ECU takes this input’s reading for wrong') + (wrong ? `: ${wrong}` : '') : input.state === 'ok' ? t('The ECU takes its reading for sound') : '');
  }
}

/** The line under the head: what is held, what came of the latest test, why nothing can be tested, or what to do. */
function says() {
  const state = io.state;
  if (io.held) {
    const output = state.outputs.find((one) => one.number === io.held.number);
    const name = output ? `${pinName(output.colour, output.place)} · ${output.label}` : '';
    return { text: io.held.left == null ? t('Holding {name}', { name }) : t('Holding {name}: {seconds} s (stops by itself in {left} s)', { name, seconds: seconds(io.held.seconds), left: seconds(io.held.left) }), kind: 'held' };
  }
  if (io.said && io.said.until > performance.now()) return { text: io.said.text, kind: 'told' };
  if (!state.live) return { text: state.outputs.length || state.inputs.length ? t('No ECU is connected: these are the inputs and outputs the tune on show assigns.') : state.why || '', kind: '' };
  if (!state.can) return { text: state.why || '', kind: 'barred' };
  if (!state.armed) return { text: t('Switch “Test outputs” on to try an output. It is on only while its Test button is held.'), kind: '' };
  return { text: t('Hold an output’s Test button to switch it on; let go and it stops. One at a time.'), kind: '' };
}

function engineSays() {
  const engine = io.state.engine;
  if (!engine) return '';
  if (engine.usb_power) return t('USB power only');
  if (engine.started || (engine.rpm != null && engine.rpm > 0)) return t('Engine running');
  return engine.rpm === 0 ? t('Engine stopped, ignition on') : '';
}

function render() {
  const state = io.state, some = Boolean(state && (state.outputs.length || state.inputs.length));
  $('io-cards').hidden = !some;
  $('io-empty').hidden = some;
  $('io-arm-box').hidden = !state || !state.live;
  $('io-sim').hidden = !state || !state.simulated;
  if (!state) {
    $('io-empty').textContent = io.why || '';
    $('io-said').textContent = '';
    $('io-engine').textContent = '';
    return;
  }
  if (!some) $('io-empty').textContent = state.why || t('No input or output is in use.');
  const shape = JSON.stringify([state.live, document.documentElement.lang, state.outputs.map((one) => [one.number, one.label, one.kind]),
    state.inputs.map((one) => [one.number, one.label])]);
  if (shape !== io.shape) { io.shape = shape; build(); }
  paintRows();
  const said = some ? says() : { text: '', kind: '' }, line = $('io-said');
  if (line.textContent !== said.text) line.textContent = said.text;
  line.dataset.kind = said.kind;
  line.dataset.tip = said.text;
  $('io-engine').textContent = engineSays();
  const arm = $('io-arm');
  arm.classList.toggle('on', Boolean(state.armed));
  arm.setAttribute('aria-checked', String(Boolean(state.armed)));
  arm.disabled = Boolean(state.locked);
  $('io-arm-box').dataset.tip = state.locked || (state.armed ? t('Testing is on for this ECU. It goes off by itself after ten minutes without a test.')
    : t('Nothing is switched on until this is on, and then only while a Test button is held'));
  if (state.simulated) $('io-sim').textContent = state.simulated.engine === 'stopped' ? t('Start the simulated engine') : t('Stop the simulated engine');
}

// ---- holding an output on -----------------------------------------------------------------------------------------

function tell(text) {
  io.said = { text, until: performance.now() + SAID_MS };
}

/** Let go: nothing more is asked, and the ECU stops by itself. ``told``: the app is told too, so that it need not wait. */
function release(told = true) {
  const held = io.held;
  if (!held) return;
  io.held = null;
  held.button.classList.remove('held');
  if (told) post('/api/io/stop', {}).catch(() => { /* it notices by itself that nothing more is asked */ });
  if (io.state) render();
}

async function hold(number, button) {
  if (io.held || button.disabled) return;
  const held = io.held = { number, button, seconds: 0, left: null };
  io.said = null;
  button.classList.add('held');
  render();
  while (io.held === held) {
    const began = performance.now();
    try {
      const answer = await post('/api/io/test', { output: number });
      held.seconds = answer.seconds;
      held.left = answer.left;
    } catch (error) {
      if (io.held === held) { tell(error.message); release(false); }
      return;
    }
    if (io.held === held) render();
    await wait(Math.max(0, BEAT_MS - (performance.now() - began)));
  }
}

/** The sheet a person reads before testing is switched on: what a test does, and what to know of each kind of
 *  output this ECU has. */
function ask() {
  const state = io.state;
  const kinds = KINDS.filter((kind) => state.outputs.some((output) => output.kind === kind && output.can));
  const items = kinds.map((kind) => `<dt>${esc(kindName(kind))} <span>${esc(t('stops by itself after {seconds} s', { seconds: seconds(state.hold_s[kind]) }))}</span></dt>
    <dd>${esc(state.cautions[kind])}</dd>`).join('');
  showSheet('io', t('Before testing outputs'), `
    <p>${esc(t('A test has the ECU switch an output on, with the engine stopped and the ignition on. The output is on only while its Test button is held: it goes off by itself half a second after the button is let go of, or when this computer or the cable goes away.'))}</p>
    <p>${esc(t('fttune asks what FT Manager’s own Test button asks. How the ECU drives the output meanwhile is decided by its firmware and cannot be set here: FuelTech says it pulses an injector and gives a coil five pulses. Try one short press before holding longer.'))}</p>
    <p>${esc(t('Test fuel and spark apart, and keep a fire extinguisher within reach.'))}</p>
    <dl class="io-cautions">${items}</dl>`,
  `<button class="ghost" type="button" data-close>${esc(t('Cancel'))}</button><button class="primary" type="button" data-io-arm>${esc(t('Switch testing on'))}</button>`);
}

async function arm(on) {
  try { await post('/api/io/arm', { on }); } catch (error) { tell(error.message); }
  await load();
}

export function wireIo() {
  const cards = $('io-cards');
  // a press on Test holds the output for as long as it lasts: the pointer is kept, so that letting go is seen
  // wherever it happens
  cards.addEventListener('pointerdown', (event) => {
    const button = event.target.closest('button[data-test]');
    if (!button || event.button !== 0) return;
    event.preventDefault();
    try { button.setPointerCapture(event.pointerId); } catch { /* an older browser: the window's own events let go */ }
    hold(Number(button.dataset.test), button);
  });
  for (const over of ['pointerup', 'pointercancel', 'lostpointercapture']) cards.addEventListener(over, () => release());
  window.addEventListener('pointerup', () => release());
  window.addEventListener('blur', () => release());
  document.addEventListener('visibilitychange', () => { if (document.hidden) release(); });
  // with the keys: Space or Enter held on a Test button
  cards.addEventListener('keydown', (event) => {
    const button = event.target.closest('button[data-test]');
    if (!button || (event.key !== ' ' && event.key !== 'Enter')) return;
    event.preventDefault();
    if (!event.repeat) hold(Number(button.dataset.test), button);
  });
  cards.addEventListener('keyup', (event) => { if (event.key === ' ' || event.key === 'Enter') release(); });
  cards.addEventListener('focusout', () => release());
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && app.view === 'io') release(); });
  cards.addEventListener('contextmenu', (event) => { if (event.target.closest('button[data-test]')) event.preventDefault(); });

  $('io-arm').addEventListener('click', () => {
    if (!io.state || !io.state.live) return;
    if (io.state.armed) { release(); arm(false); return; }
    if (!io.state.locked) ask();
  });
  $('sheet').addEventListener('click', (event) => {
    if (!event.target.closest('[data-io-arm]')) return;
    closeSheet();
    arm(true);
  });
  $('io-sim').addEventListener('click', async () => {
    release();
    try { await post('/api/demo/engine', { running: io.state.simulated.engine === 'stopped' }); } catch (error) { tell(error.message); }
    load();
  });
}
