// fttune, part of the page
// What is connected: the top row, the state fetched from the app, and the engine values always in view.

import { $, api, app, BACKEND, DEFAULT_PORT, esc, fmt, FRESH_S, ICONS, PORT_KEPT, store } from './core.js';
import { t } from './i18n.js';
import { buildTableList } from './tables.js';
import { paintMenu } from './menu.js';
import { buildTiles, renderDebug } from './live.js';
import { route } from './app.js';
import { refreshDash } from './dash.js';
import { shownAs } from './units.js';
import { downloads, howToOpen, RELEASES, sayUpdate, system } from './update.js';
import { differencesAsked } from './differences.js';
import { tunePanelState } from './tune-panel.js';
import { paintReportButton } from './send-report.js';

export function liveIsFresh() {
  const frame = app.frame;
  return Boolean(frame && frame.age != null && frame.age < FRESH_S);
}

export function connection() {
  const info = app.info;
  if (app.down) {
    return { kind: 'critical', label: t('fttune is not running'), facts: t('The program behind this page stopped answering. Start it again.') };
  }
  if (!info || info.source === 'none') {
    return { kind: 'idle', label: t('Nothing open'), facts: t('Start fttune with an ECU or a map file.') };
  }
  const map = info.map, unit = info.unit;
  // a tune file that is open: its name, and what it says it is
  const file = map ? `<b>${esc(String(map.file || '').split('/').pop() || t('a tune file'))}</b> · ${
    t('{tune} for {product}', { tune: esc(map.name || t('unnamed tune')), product: esc(map.product) })} · ${t('firmware {version}', { version: esc(map.firmware) })}` : '';
  if (info.source === 'file') return { kind: 'idle', label: t('Tune file'), facts: `${file} · ${t('no ECU connected')}` };
  // the ECU's tune kept while the ECU is away: what is on show then, and until what was changed in it is decided on
  const copy = info.copy && info.copy.shown ? info.copy : null;
  if (!info.connected) {
    if (info.viewing) return { kind: 'idle', label: t('Tune file'), facts: `${file} · ${t('no ECU connected')}` };
    if (copy) {
      return { kind: 'warning', label: t('ECU away'), facts: `<b>${esc(copy.unit.product || t('ECU'))}</b> · ${
        t('its tune as it was at {when}', { when: esc(copy.seen) })} · ${t('what you change is kept until it is back')}` };
    }
    return { kind: 'critical', label: t('Not connected'), facts: esc(info.problem || t('No ECU found.')) };
  }
  const fresh = liveIsFresh();
  const slot = app.frame && app.frame.slot != null ? t('map {slot} of {slots} in use', { slot: app.frame.slot + 1, slots: unit.map_slots })
    : t('{count} map slots', { count: unit.map_slots });
  const rate = fresh ? ` · ${t('{count} updates a second', { count: Math.round(app.frame.rate) })}` : '';
  // with a file open beside the unit, the top row says what is looked at: the file, and that it is not what the unit holds
  const facts = info.viewing ? `${file} · ${t('a file, not the tune in the ECU')}`
    : copy ? `<b>${esc(unit.product)}</b> · ${slot} · ${t('your tune from while it was away, not yet in the ECU')}`
      : `<b>${esc(unit.product)}</b> · ${t('firmware {version}', { version: esc(unit.firmware) })} · ${slot}${rate}`;
  if (info.viewing || copy) {
    const demo = info.source === 'demo';
    return fresh ? { kind: demo ? 'sim' : 'good', label: demo ? t('Simulated ECU') : t('Connected'), facts }
      : { kind: 'warning', label: demo ? t('Simulated ECU, no live values') : t('Connected, no live values'), facts };
  }
  if (info.source === 'demo') {
    return fresh
      ? { kind: 'sim', label: t('Simulated ECU'), facts: `${facts} · ${t('a made-up engine running {tune}', { tune: esc(map ? map.name : t('a map')) })}` }
      : { kind: 'warning', label: t('Simulated ECU, no live values'), facts };
  }
  return fresh ? { kind: 'good', label: t('Connected'), facts } : { kind: 'warning', label: t('Connected, no live values'), facts };
}

export function renderConnection() {
  const now = connection();
  const state = $('conn-state');
  if (state.dataset.kind !== now.kind) {
    state.dataset.kind = now.kind;
    state.className = `state ${now.kind}`;
    state.querySelector('.icon').innerHTML = ICONS[now.kind];
  }
  const label = state.querySelector('.label');
  if (label.textContent !== now.label) label.textContent = now.label;
  const facts = $('conn-facts');
  if (facts.dataset.html !== now.facts) {
    facts.dataset.html = now.facts;
    facts.innerHTML = now.facts;
    facts.title = facts.textContent;
  }
  $('vitals').classList.toggle('stale', !liveIsFresh());
  paintReportButton();
  renderAway();
}

// ---- while fttune does not answer: the page behind blurred, and how to start it -------------------------------------

// whether the browser lets this page, served from the web, reach this computer: 'prompt' (it asks once), 'granted',
// 'denied', or null where the browser does not ask (Chrome asks; its permission has had two names)
let reach = null, reachAsked = false;

function askReach() {
  if (reachAsked || !BACKEND || !navigator.permissions) return;
  reachAsked = true;
  const look = (names) => {
    if (!names.length) return;
    navigator.permissions.query({ name: names[0] }).then((status) => {
      reach = app.reach = status.state;               // (a report says it too: send-report.js)
      status.onchange = () => { reach = app.reach = status.state; renderAway(); };
      renderAway();
    }, () => look(names.slice(1)));
  };
  look(['loopback-network', 'local-network-access']);
}

export function renderAway() {
  // the layer lies over the page from the first paint (index.html) until fttune first answers, the card on it once
  // fttune is late or gone: the page is never seen empty, nor sharp before it blurs
  const away = $('away'), card = away.querySelector('.away-card');
  const shown = app.down || !app.info;
  if (away.hidden !== !shown) away.hidden = !shown;
  const said = shown && (app.down || app.slow);
  if (card.hidden !== !said) card.hidden = !said;
  if (!said) return;
  askReach();
  const windows = /Win/.test(navigator.platform);
  const where = BACKEND ? BACKEND.replace(/^https?:\/\//, '') : window.location.host;
  // the page from the web before any fttune answered: this computer may not have it yet, so the card offers it first
  const fresh = Boolean(BACKEND) && !app.info;
  const blocked = Boolean(BACKEND) && reach === 'denied';
  // how the fttune that answered last was installed: the app is started again from the system, not by a command
  const kind = app.info && app.info.update ? app.info.update.installed : null;
  const installedApp = Boolean(kind) && kind !== 'source';
  const again = { windows: t('Start fttuner again from the Start menu, and the page connects by itself.'),
    mac: t('Open fttuner again from Applications, and the page connects by itself.'),
    linux: t('Start fttuner again from your applications, and the page connects by itself.') }[system()];
  const [title, lead] = blocked
    ? [t('This browser keeps the page from fttune'),
      t('Allow this site to reach apps and services on this device, in the site’s settings beside the address, then reload the page.')]
    : BACKEND && reach === 'prompt' && !app.down
      ? [t('Allow the page to reach fttune'),
        t('Your browser asks whether this site may reach apps and services on this device. Allow it, and the page finds the fttune running on this computer.')]
      : app.updating
        ? [t('fttune is being updated'), t('It starts again by itself in a moment, and the page connects to it.')]
        : fresh
          ? [t('Start fttuner on this computer'),
            t('This page shows an ECU’s tune, live data and logs through fttuner, which runs on the computer the ECU’s USB cable is plugged into. Install it and start it, and the page connects by itself.')]
          : [t('fttune stopped'), installedApp && again ? again
            : t('The program behind this page stopped answering. Start it again, and the page connects by itself.')];
  const command = windows ? 'py tuner\\bin\\fttune' : './tuner/bin/fttune';
  const lines = [[command, t('the ECU on the USB cable')], [`${command} --demo`, t('a simulated ECU, to look around')]]
    .map(([line, what]) => `<li><code translate="no">${esc(line)}</code><span>${esc(what)}</span></li>`).join('');
  const ways = !blocked && !app.updating && !fresh && !installedApp ? lines : '';
  const get = fresh && !blocked ? downloads() : [];
  const getting = get.map((file, at) => `<a class="${at ? 'ghost' : 'primary'}" href="${esc(file.href)}">${esc(file.label)}</a>`).join('')
    + `<a class="ghost" href="${RELEASES}" target="_blank" rel="noopener">${esc(get.length ? t('Other systems') : t('Download fttuner'))}</a>`;
  // Chrome not yet allowed to let this page reach this computer: a question closed without an answer is no refusal,
  // and fttune is then out of reach as if it were not running, so the card says both
  const unasked = Boolean(BACKEND) && reach === 'prompt' && app.down && !blocked;
  const html = `${esc(title)}|${esc(lead)}|${ways}|${fresh && !blocked ? getting : ''}|${where}|${unasked}|${blocked}|${app.updating}`;
  if (away.dataset.html === html) return;
  away.dataset.html = html;
  $('away-title').textContent = title;
  $('away-lead').textContent = lead;
  $('away-ways').innerHTML = ways;
  $('away-ways').hidden = !ways;
  $('away-get').hidden = !(fresh && !blocked);
  $('away-downloads').innerHTML = fresh && !blocked ? getting : '';
  $('away-get-why').textContent = howToOpen();
  $('away-get-why').hidden = !howToOpen();
  $('away-look').hidden = blocked;
  $('away-where').textContent = t('Looking for fttune at {address}', { address: where });
  $('away-note').hidden = !unasked;
  $('away-more').hidden = !BACKEND || blocked || Boolean(app.updating);
  $('away-source').hidden = !fresh;
  $('away-source-ways').innerHTML = fresh ? lines : '';
  if (document.activeElement !== $('away-port')) $('away-port').value = new URL(BACKEND || window.location.href).port || String(DEFAULT_PORT);
}

/** Advanced, on the card of the page served from the web: the port of the fttune to look for (--port), kept in
 *  this browser. The page starts again on it. */
export function wireAway() {
  $('away-unfold').addEventListener('click', () => {
    const more = $('away-more'), open = more.dataset.open !== 'true';
    more.dataset.open = String(open);
    $('away-unfold').setAttribute('aria-expanded', String(open));
  });
  const connect = () => {
    const box = $('away-port'), port = Number(box.value.trim());
    const fine = Number.isInteger(port) && port > 0 && port < 65536;
    box.classList.toggle('bad', !fine);
    if (!fine) { box.focus(); return; }
    store.set(PORT_KEPT, port === DEFAULT_PORT ? '' : String(port));
    const url = new URL(window.location.href);
    url.searchParams.delete('port');                     // (one in the address would win over the setting)
    if (url.href === window.location.href) window.location.reload(); else window.location.replace(url.href);
  };
  $('away-connect').addEventListener('click', connect);
  $('away-port').addEventListener('keydown', (event) => { if (event.key === 'Enter') connect(); });
  $('away-port').addEventListener('input', () => $('away-port').classList.remove('bad'));
}

export async function refresh() {
  let info;
  try {
    info = await api('/api/state');
  } catch {
    app.down = true;
    renderConnection();
    return;
  }
  app.down = false;
  const unit = info.unit || {}, map = info.map || {};
  const signature = [info.source, info.connected, unit.serial, unit.map_format, map.file, map.name, info.tables.length,
    info.viewing && info.viewing.file, Boolean(info.copy && info.copy.shown)].join('|');
  const watching = info.watching.map((channel) => channel.id).join(',');
  const changed = signature !== app.signature, rewatched = watching !== app.watching;
  // the units values are shown in: a person's choice, or the ECU's own screen's (units.js)
  const units = JSON.stringify([info.prefs && info.prefs.units, info.display]), reunit = units !== app.units;
  app.units = units;
  app.info = info;
  app.revision = info.revision;           // what the live values say when someone else changed the unit's tune (app.js)
  app.signature = signature;
  app.watching = watching;
  if (changed) {
    const known = await api('/api/channels').catch(() => []);
    app.channels = new Map(known.map((channel) => [channel.id, channel]));
    app.history.clear();
    app.table = null;
    app.parameter = null;
    buildVitals();
    buildTableList();
    route();
  } else if (reunit) buildVitals();
  if (changed || rewatched || reunit) buildTiles();
  if (reunit) window.dispatchEvent(new CustomEvent('fttune-units'));
  paintMenu();
  $('tune-close').hidden = !info.viewing;
  renderConnection();
  renderDebug();
  refreshDash();
  sayUpdate();
  differencesAsked(info);                 // the ECU is back with something to decide: its sheet, once
  tunePanelState();                       // Autotune's settings changed: what a log suggests is worked out again
}

// ---- always in view: the engine's main values --------------------------------------------------

export function buildVitals() {
  const box = $('vitals');
  const info = app.info;
  const unit = (channel) => shownAs(channel.unit, info.display).unit;        // in the units chosen (units.js)
  const shown = info.connected ? info.vitals.map((id) => app.channels.get(id)).filter(Boolean) : [];
  box.hidden = shown.length === 0;
  box.innerHTML = shown.map((channel) => `<div class="vital" title="${esc(channel.label)}">
    <div class="label">${esc(channel.label)}</div>
    <div class="value"><span class="number">–</span><span class="unit">${esc(unit(channel))}</span></div></div>`).join('');
  app.vitals = shown.map((channel, i) => ({ channel, number: box.children[i].querySelector('.number'), text: '' }));
}

export function paintNumbers(items) {
  const values = app.frame ? app.frame.values : {}, display = app.info && app.info.display;
  for (const item of items) {
    const view = shownAs(item.channel.unit, display);                        // in the units chosen (units.js)
    const text = fmt(view.value(values[item.channel.id]), view.decimals(item.channel.decimals));
    if (text !== item.text) {
      item.text = text;
      item.number.textContent = text;
    }
  }
}

// ---- tables --------------------------------------------------------------------------------------
