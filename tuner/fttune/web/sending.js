// fttune, part of the page
// Sending the tune file that is open to a spare map slot of the ECU: choosing the slot, watching it go, what came of it.
// And rehearsing that: everything a sending reads is read, the map in use is compared with the tune, nothing is written.

import { $, api, app, esc } from './core.js';
import { t } from './i18n.js';
import { refresh } from './connection.js';

const send = { slots: [], slot: null, timer: null, sure: false, wanted: 0 };

const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const mapName = (slot) => (slot.name && slot.name.trim() ? t('map {slot} (“{name}”)', { slot: slot.slot + 1, name: slot.name.trim() })
  : t('map {slot}', { slot: slot.slot + 1 }));

function show(body, actions, title = t('Send this tune to the ECU')) {
  $('send-title').textContent = title;
  $('send-body').innerHTML = body;
  $('send-actions').innerHTML = actions;
  $('send').hidden = false;
}

function closeSend() {
  clearInterval(send.timer);
  send.timer = null;
  $('send').hidden = true;
}

/** What stands in the way of sending a tune, and the next step where there is one. */
function missing(info) {
  const needsFile = info.connected && !info.viewing;
  show(needsFile
    ? `<p><b>${t('There is no tune file open to send.')}</b> ${t('What is shown now is the tune the ECU itself holds, and that is only read so far: it cannot be changed and sent back from here yet.')}</p>
      <p>${t('What is sent is a tune file. Open one, and it can be sent to a map slot that is not in use, or the sending rehearsed, which only reads.')}</p>`
    : `<p><b>${t('A tune cannot be sent right now.')}</b> ${esc(info.send.why || '')}</p>`,
  `<button class="ghost" data-do="close" type="button">${t('Close')}</button>
    ${needsFile ? `<button class="primary" data-do="open" type="button">${t('Open tune file…')}</button>` : ''}`, t('Send a tune to the ECU'));
}

/** A tune file was opened: if that was asked for from this dialog a moment ago, go on to choosing the slot. */
export function resumeSend() {
  const asked = send.wanted;
  send.wanted = 0;
  if (asked && Date.now() - asked < 120000 && app.info && app.info.viewing) openSend();
}

/** Open the dialog: which slot is the tune to go to? */
export async function openSend() {
  const info = app.info;
  if (!info || !info.send) return;
  if (!(info.send.can || info.send.rehearse)) { missing(info); return; }
  if (info.sending && !['done', 'failed'].includes(info.sending.stage)) { watch(); return; }      // one is under way
  show(`<p class="quiet">${t('Asking the ECU about its map slots…')}</p>`, `<button class="ghost" data-do="close" type="button">${t('Cancel')}</button>`);
  try {
    send.slots = (await api('/api/unit/slots')).slots;
  } catch (error) {
    show(`<p>${esc(error.message)}.</p>`, `<button class="ghost" data-do="close" type="button">${t('Close')}</button>`);
    return;
  }
  send.slot = (send.slots.find((slot) => !slot.in_use) || {}).slot;
  choose();
}

function choose() {
  const info = app.info, used = send.slots.find((slot) => slot.in_use);
  const real = info.source === 'usb';
  const file = esc(info.viewing ? info.viewing.file : t('the tune'));
  const changes = info.edit.changes.length;
  const named = (slot) => esc((slot.name || '').trim() || t('no name'));
  const slots = send.slots.map((slot) => (slot.in_use
    ? `<button type="button" disabled><b>${t('Map {slot}', { slot: slot.slot + 1 })}</b><span>${named(slot)}</span><i>${t('in use: left as it is')}</i></button>`
    : `<button type="button" data-slot="${slot.slot}" aria-pressed="${slot.slot === send.slot}"><b>${t('Map {slot}', { slot: slot.slot + 1 })}</b><span>${named(slot)}</span><i>${t('will be replaced')}</i></button>`)).join('');
  const goes = !changes ? t('<b>{file}</b> goes into a map slot that is not in use.', { file })
    : changes === 1 ? t('<b>{file}</b>, with your {count} change, goes into a map slot that is not in use.', { file, count: changes })
      : t('<b>{file}</b>, with your {count} changes, goes into a map slot that is not in use.', { file, count: changes });
  show(`<p>${goes}
      ${used ? t('The map the engine runs on ({map}) is not touched.', { map: esc(mapName(used)) }) : t('The map the engine runs on is not touched.')}</p>
    <div class="send-slots" role="group" aria-label="${t('The slot to send the tune to')}">${slots}</div>
    <ul class="send-how">
      <li>${t('What the chosen slot holds now is saved to a file first.')}</li>
      <li>${info.send.by_hash
    ? t('The tune is tidied up and encoded the way FT Manager does it. The ECU is asked what the slot already holds, and only what differs is written, with the log settings and the name.')
    : t('The tune is tidied up and encoded the way FT Manager does it, and every parameter is written.')}</li>
      <li>${t('Everything written is then read back and compared.')}</li>
      <li>${t('The ECU goes on running its present map until you choose otherwise.')}</li>
    </ul>
    <p class="send-warn">${!info.send.can
    ? esc(info.send.why || t('Writing to this ECU is locked.'))
    : real
      ? t('This is a real ECU, and sending a tune has never been tried on one. Have the ignition on, the engine stopped, and a way to put the ECU right with FT Manager if it goes wrong.')
      : t('This is the simulated ECU: nothing real is written.')}</p>
    <p class="quiet">${t('<b>Rehearse</b> does everything a sending does except write: the tune is prepared, what the chosen slot holds is read, and the map in use is compared with this tune, parameter by parameter.')}</p>`,
  `<button class="ghost" data-do="close" type="button">${t('Cancel')}</button>
    <button class="ghost" data-do="rehearse" type="button"${send.slot == null ? ' disabled' : ''} title="${t('Reads only: nothing is written to the ECU')}">${t('Rehearse (reads only)')}</button>
    <button class="primary" data-do="start" type="button"${send.slot == null || !info.send.can ? ' disabled' : ''}${info.send.can ? '' : ` title="${t('Writing to this ECU is locked')}"`}>${
  send.slot == null ? t('Send to map') : t('Send to map {slot}', { slot: send.slot + 1 })}</button>`);
}

async function start(rehearsal) {
  try {
    await post(rehearsal ? '/api/unit/rehearse' : '/api/unit/send', { slot: send.slot });
  } catch (error) {
    show(`<p><b>${rehearsal ? t('No rehearsal was made.') : t('Nothing was sent.')}</b> ${esc(error.message)}</p>`,
      `<button class="ghost" data-do="close" type="button">${t('Close')}</button>`);
    return;
  }
  watch();
}

// the steps of a sending by the program's own names for them (it compares those), and how the page says each
const stage = (name) => ({ preparing: t('Preparing what to send'), 'keeping what the slot holds': t('Saving what the slot holds now'),
  writing: t('Writing'), 'reading back': t('Reading back and comparing'),
  'reading the slot': t('Reading what the slot holds now'), 'reading the map in use': t('Comparing the map in use with this tune'),
  'asking what the slot holds': t('Asking the ECU what the slot already holds') }[name] || name);

function watch() {
  const tick = async () => {
    let sending;
    try { sending = (await api('/api/unit/sending')).sending; } catch { return; }
    if (!sending) { closeSend(); return; }
    if (sending.stage === 'done' || sending.stage === 'failed') {
      clearInterval(send.timer);
      send.timer = null;
      result(sending);
      refresh();
      return;
    }
    const share = sending.total ? sending.done / sending.total : 0;
    const values = { file: esc(sending.file), slot: sending.slot + 1 };
    show(`<p>${sending.rehearsal ? t('Rehearsing the sending of <b>{file}</b> to map {slot}: reading only, nothing is written.', values)
      : t('Sending <b>{file}</b> to map {slot}.', values)} ${t('Leave the ECU switched on and the cable in.')}</p>
      <p class="send-stage">${esc(stage(sending.stage))}${sending.total ? ` · ${t('{done} of {total}', { done: sending.done, total: sending.total })}` : '…'}</p>
      <div class="send-bar"><i style="width:${(share * 100).toFixed(1)}%"></i></div>`, '');
  };
  clearInterval(send.timer);
  send.timer = setInterval(tick, 250);
  tick();
}

function listed(title, names) {
  if (!names.length) return '';
  const first = esc(names.slice(0, 8).join(', '));
  return `<p>${esc(title)} ${names.length > 8 ? t('{names} and {count} more', { names: first, count: names.length - 8 }) : first}.</p>`;
}

/** What a sending left out, or would leave out, as the slot already held it (from map format 182 on). */
function held(found, rehearsal) {
  const count = (found.held || []).length, slot = found.slot + 1;       // hundreds of them: a count says it, their names do not
  return (found.unhashed ? `<p>${esc(found.unhashed)}</p>` : '') +
    (count ? `<p>${rehearsal ? t('Map {slot} already holds {count} of them, which a sending leaves out, as FT Manager does.', { slot, count })
      : t('Map {slot} already held {count} of them, which were not written, as FT Manager leaves them.', { slot, count })}</p>` : '') +
    listed(rehearsal ? t('The ECU gave no hash for these (all zeros), so a sending would leave them out, as FT Manager does:')
      : t('The ECU gave no hash for these (all zeros), so they were not written, as FT Manager leaves them:'), found.blank || []);
}

/** What came of a rehearsal: what could be read, and how the map in use compares with the tune. */
function rehearsed(sending) {
  const found = sending.result, slot = sending.slot + 1;
  const close = `<button class="ghost" data-do="close" type="button">${t('Close')}</button>`;
  if (!found) {
    show(`<p><b>${t('No rehearsal could be made.')}</b> ${esc(sending.problem || '')}</p>`, close);
    return;
  }
  const used = found.in_use, all = found.read === found.total && !found.unread.length;
  const formats = found.tune_format && found.unit_format && found.tune_format !== found.unit_format
    ? ` ${t('The tune is in format {tune}; it is rewritten for the ECU’s format {ecu}, as FT Manager does.', { tune: found.tune_format, ecu: found.unit_format })}` : '';
  const whole = used.same === used.compared;
  // every parameter the two slots both have reads the same: the same tune twice, or slots the ECU does not keep apart
  const twins = found.in_both >= 20 && found.alike === found.in_both
    ? `<p class="send-warn">${t('<b>Map {slot} reads exactly like map {other}</b> ({count} parameters, every one the same).', { slot, other: used.slot + 1, count: found.alike })}
        ${t('Either the two slots hold the same tune, or this ECU does not keep its slots apart the way fttune takes it to, and then a sending could land on the map in use.')}
        ${t('Find out which on the ECU’s own screen before sending anything.')}</p>` : '';
  show(`<p><b>${sending.problem ? t('The rehearsal stopped early.') : t('Rehearsed.')} ${t('Nothing was written.')}</b> ${esc(sending.problem || '')}</p>
    <p>${found.by_hash && found.would_write !== found.total
    ? t('The sending would write {count} of {total} parameters to map {slot}.', { count: found.would_write, total: found.total, slot })
    : t('The sending would write {count} parameters to map {slot}.', { count: found.would_write ?? found.total, slot })}${formats}</p>
    ${held(found, true)}
    ${listed(t('Before sending, FT Manager tidies a tune up; done here, that changed:'), found.tidied || [])}
    <p>${all ? t('<b>Map {slot}</b>, where the tune would go: all {total} could be read, which is what a sending saves first.', { slot, total: found.total })
    : t('<b>Map {slot}</b>, where the tune would go: {read} of {total} could be read, which is what a sending saves first.', { slot, read: found.read, total: found.total })}${
  found.lacks ? ` ${t('Of {count} of them the ECU says that slot has none.', { count: found.lacks })}` : ''}</p>
    ${listed(t('Could not be read:'), found.unread)}${twins}
    <p>${whole ? t('<b>Map {slot}</b>, the one in use, against this tune: all {count} parameters are the same.', { slot: used.slot + 1, count: used.compared })
    : t('<b>Map {slot}</b>, the one in use, against this tune: {same} of {count} parameters are the same.', { slot: used.slot + 1, same: used.same, count: used.compared })}</p>
    ${listed(t('Different:'), used.differing)}${listed(t('The ECU has no such thing, so a sending leaves these out, as FT Manager does:'), used.absent)}
    ${listed(t('Kept under a password by the ECU, so not compared:'), used.locked)}${listed(t('Could not be read:'), used.unread)}
    <p class="quiet">${t('If the ECU runs this very tune, nearly every parameter is the same.')}
      ${t('A real ECU gives the map in use as it works with it, and that differs in places from what it was sent (on an FT550: two input blocks, the datalogger’s list, the log settings).')}</p>`, close);
}

function result(sending) {
  if (sending.rehearsal) { rehearsed(sending); return; }
  const found = sending.result, slot = sending.slot + 1;
  const kept = found && found.kept_in ? `<p class="quiet">${t('What map {slot} held before is kept in {file}.', { slot, file: esc(found.kept_in) })}</p>` : '';
  const close = `<button class="ghost" data-do="close" type="button">${t('Close')}</button>`;
  if (!found || !found.complete) {
    show(`<p><b>${t('The tune was not sent.')}</b> ${esc(sending.problem || '')}</p>${kept}`, close);
    return;
  }
  const skipped = listed(t('The ECU says it has no such thing, so these were left out, as FT Manager leaves them out:'), found.unknown) +
    listed(t('The ECU refused these and keeps what it had, which FT Manager counts as done too:'), found.not_taken || []) +
    held(found, false);
  if (!found.verified) {
    show(`<p><b>${t('Map {slot} was written, but it could not all be confirmed.', { slot })}</b> ${
      t('{written} of {total} parameters were taken by the ECU.', { written: found.written, total: found.to_write ?? found.total })}</p>
      ${listed(t('Read back different from what was sent:'), found.differing)}${listed(t('Could not be read back:'), found.unread)}${skipped}
      <p>${t('Do not select map {slot} before this is understood.', { slot })} ${t('The ECU still runs the map it ran before.')}</p>${kept}`, close);
    return;
  }
  send.sure = false;
  const all = found.held && found.held.length
    ? t('The {count} parameters that differed were written, read back and found the same.', { count: found.written })
    : t('All {count} parameters were written, read back and found the same.', { count: found.written });
  show(`<p><b>${t('Map {slot} now holds this tune.', { slot })}</b> ${all}</p>${skipped}
    ${listed(t('Before sending, FT Manager tidies a tune up; done here, that changed:'), found.tidied || [])}
    <p>${t('The ECU still runs the map it ran before.')}</p>${kept}`,
  `${close}<button class="primary" data-do="use" data-slot="${sending.slot}" type="button">${t('Make map {slot} the one in use…', { slot })}</button>`);
}

async function use(button) {
  const slot = Number(button.dataset.slot);
  if (!send.sure) {                                         // the engine will run on it: it asks once more, in place
    send.sure = true;
    button.textContent = t('The engine will run on map {slot} from then on. Press again', { slot: slot + 1 });
    return;
  }
  button.disabled = true;
  try {
    const answer = await post('/api/unit/activate', { slot });
    show(`<p><b>${answer.in_use === slot ? t('The ECU now runs map {slot}.', { slot: slot + 1 })
      : t('The ECU took the request, but does not report map {slot} as in use yet.', { slot: slot + 1 })}</b></p>`,
    `<button class="ghost" data-do="close" type="button">${t('Close')}</button>`);
  } catch (error) {
    show(`<p><b>${t('The map in use was not changed.')}</b> ${esc(error.message)}</p>`, `<button class="ghost" data-do="close" type="button">${t('Close')}</button>`);
  }
  refresh();
}

export function wireSend() {
  $('send').addEventListener('click', (event) => {
    const slot = event.target.closest('button[data-slot]:not([data-do])');
    if (slot) { send.slot = Number(slot.dataset.slot); choose(); return; }
    const button = event.target.closest('button[data-do]');
    if (!button) return;
    if (button.dataset.do === 'close') closeSend();
    else if (button.dataset.do === 'open') { closeSend(); send.wanted = Date.now(); $('tune-file').click(); }
    else if (button.dataset.do === 'start') start(false);
    else if (button.dataset.do === 'rehearse') start(true);
    else if (button.dataset.do === 'use') use(button);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !$('send').hidden && !send.timer) closeSend();      // not while a tune is on its way
  });
}
