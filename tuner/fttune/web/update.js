// fttune, part of the page
// A newer fttune: said in the note under the top bar, with Update now; how far an update is; that it is done. And
// where the app for this computer is downloaded from (the card shown while fttune does not answer).

import { api, app, BACKEND, PAGE, store } from './core.js';
import { t } from './i18n.js';
import { hideNotice, notify } from './menu.js';

export const RELEASES = 'https://github.com/thumsl/fttuner/releases';
const LATER = 'fttune-update-later';        // the version "Later" was chosen for, in this browser
let said = '';                              // what the note last said of updates, so that it is said once
let before = null;                          // the version of fttune the page first found behind it

/** The system this browser runs on: 'windows', 'mac', 'linux' or ''. */
export function system() {
  const platform = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '';
  if (/Win/i.test(platform)) return 'windows';
  if (/Mac/i.test(platform)) return 'mac';
  if (/Linux|X11/i.test(platform) && !/Android/i.test(navigator.userAgent)) return 'linux';
  return '';
}

/** The app's files for this browser's system: [{ label, file }], the first the main one; [] where there is none. */
export function downloads() {
  const latest = (file) => `${RELEASES}/latest/download/${file}`;
  switch (system()) {
    case 'windows': return [{ label: t('Download fttuner for Windows'), href: latest('fttuner-windows-x64-setup.exe') }];
    case 'mac': return [{ label: t('Download fttuner for Mac'), href: latest('fttuner-macos-arm64.dmg') }];
    case 'linux': return [
      { label: t('Download for Ubuntu, Debian, Mint (.deb)'), href: latest('fttuner-linux.deb') },
      { label: t('Fedora, openSUSE (.rpm)'), href: latest('fttuner-linux.rpm') }];
    default: return [];
  }
}

/** How to open what was downloaded, the first time (the app is not signed yet). */
export function howToOpen() {
  switch (system()) {
    case 'windows': return t('Windows may say it protected your PC: choose More info, then Run anyway. fttuner then runs in the tray, starts with Windows, and this page connects by itself.');
    case 'mac': return t('For Macs with Apple silicon. Drag fttuner to Applications and open it; the first time, macOS asks you to allow it in System Settings, under Privacy & Security. fttuner then runs in the menu bar.');
    case 'linux': return t('Open the file to install it, then start fttuner from your applications. It runs in the tray, and lets your user reach the ECU over USB.');
    default: return '';
  }
}

async function install() {
  try {
    const answer = await api('/api/update', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    app.updating = (answer.update.installing || {}).version || true;
    sayUpdate();
  } catch (error) {
    notify(t('fttune was not updated: {why}', { why: error.message }));
  }
}

/** Say what there is to say of updates, after each fetch of the state: a newer fttune, this page being newer than
 *  the fttune behind it, an update under way, failed or done. */
export function sayUpdate() {
  const info = app.info;
  if (!info) return;
  const update = info.update || null, installing = update && update.installing;
  if (before === null) before = info.version || '';
  if (!app.down && info.version && before && info.version !== before) {
    // the new fttune answers: a page it serves itself is reloaded, as the old one would not match it
    app.updating = false;
    before = info.version;
    if (!BACKEND) { window.location.reload(); return; }
    return say(`done|${info.version}`, t('fttune was updated to {version}.', { version: info.version }));
  }
  if (installing && installing.stage !== 'failed') {
    // an update under way, wherever it was asked for (here, another tab, the icon's menu): while fttune is away
    // for it, the card says so (connection.js)
    app.updating = installing.version || true;
    const share = installing.total ? ` ${Math.floor((100 * installing.done) / installing.total)} %` : '';
    if (installing.waiting) {
      return say(`waiting|${installing.waiting}`, t('fttune {version} is ready, and starts once this is over: {why}',
        { version: installing.version, why: installing.waiting }));
    }
    return say(`installing|${installing.stage}|${share}`, installing.stage === 'starting'
      ? t('fttune {version} is starting; this page connects to it by itself.', { version: installing.version })
      : t('Downloading fttune {version}…{share}', { version: installing.version, share }));
  }
  if (installing && installing.stage === 'failed') {
    app.updating = false;
    return say(`failed|${installing.attempt}`, t('fttune was not updated: {why}', { why: installing.problem }),
      update.can_install ? [{ label: t('Try again'), run: install }] : []);
  }
  const ahead = info.page < PAGE, available = Boolean(update && update.available);
  if (info.page > PAGE) return say('behind', t('This page is older than the fttune behind it: reload it.'));
  if (!ahead && !available) return;
  if (!ahead && store.get(LATER) === update.latest) return;
  let text = ahead
    ? t('This page is newer than the fttune running on this computer: some of it will not work until fttune is updated.')
    : t('fttune {latest} is out; this computer runs {version}.', { latest: update.latest, version: update.version });
  const actions = [];
  if (update && update.can_install) actions.push({ label: t('Update now'), run: install });
  else if (!update || update.installed === 'source') text += ` ${t('Update it with git pull in the fttuner folder, then start it again.')}`;
  else actions.push({ label: t('Download'), href: update.url });
  if (update && update.latest) actions.push({ label: t('What’s new'), href: update.url });
  if (!ahead) actions.push({ label: t('Later'), run: () => { store.set(LATER, update.latest); hideNotice(); } });
  return say(`${ahead ? 'ahead' : 'out'}|${update ? update.latest : ''}`, text, actions);
}

function say(key, text, actions = []) {
  if (key === said) return;
  said = key;
  notify(text, actions);
}
