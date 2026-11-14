// fttune, part of the page
// Sending the tune file that is open to a spare map slot of the unit: choosing the slot, watching it go, what came of it.
// And rehearsing that: everything a sending reads is read, the map in use is compared with the tune, nothing is written.

import { $, api, app, esc } from './core.js';
import { refresh } from './connection.js';

const send = { slots: [], slot: null, timer: null, sure: false, wanted: 0 };

const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const mapName = (slot) => `map ${slot.slot + 1}${slot.name && slot.name.trim() ? ` (“${slot.name.trim()}”)` : ''}`;

function show(body, actions, title = 'Send this tune to the unit') {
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
    ? `<p><b>There is no tune file open to send.</b> What is shown now is the tune the unit itself holds, and that is only read so far:
        it cannot be changed and sent back from here yet.</p>
      <p>What is sent is a tune file. Open one, and it can be sent to a map slot that is not in use, or the sending rehearsed, which only reads.</p>`
    : `<p><b>A tune cannot be sent right now.</b> ${esc(info.send.why || '')}</p>`,
  `<button class="ghost" data-do="close" type="button">Close</button>
    ${needsFile ? '<button class="primary" data-do="open" type="button">Open tune file…</button>' : ''}`, 'Send a tune to the unit');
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
  show('<p class="quiet">Asking the unit about its map slots…</p>', '<button class="ghost" data-do="close" type="button">Cancel</button>');
  try {
    send.slots = (await api('/api/unit/slots')).slots;
  } catch (error) {
    show(`<p>${esc(error.message)}.</p>`, '<button class="ghost" data-do="close" type="button">Close</button>');
    return;
  }
  send.slot = (send.slots.find((slot) => !slot.in_use) || {}).slot;
  choose();
}

function choose() {
  const info = app.info, used = send.slots.find((slot) => slot.in_use);
  const real = info.source === 'usb';
  const file = info.viewing ? info.viewing.file : 'the tune';
  const changes = info.edit.changes.length;
  const slots = send.slots.map((slot) => (slot.in_use
    ? `<button type="button" disabled><b>Map ${slot.slot + 1}</b><span>${esc((slot.name || '').trim() || 'no name')}</span><i>in use: left as it is</i></button>`
    : `<button type="button" data-slot="${slot.slot}" aria-pressed="${slot.slot === send.slot}"><b>Map ${slot.slot + 1}</b><span>${esc((slot.name || '').trim() || 'no name')}</span><i>will be replaced</i></button>`)).join('');
  show(`<p><b>${esc(file)}</b>${changes ? `, with your ${changes} change${changes === 1 ? '' : 's'},` : ''} goes into a map slot that is not in use.
      The map the engine runs on${used ? ` (${esc(mapName(used))})` : ''} is not touched.</p>
    <div class="send-slots" role="group" aria-label="The slot to send the tune to">${slots}</div>
    <ul class="send-how">
      <li>What the chosen slot holds now is saved to a file first.</li>
      <li>FT Manager’s own code turns the tune into what is sent; fttune only carries it.</li>
      <li>Everything written is then read back and compared.</li>
      <li>The unit goes on running its present map until you choose otherwise.</li>
    </ul>
    <p class="send-warn">${!info.send.can
    ? esc(info.send.why || 'Writing to this unit is locked.')
    : real
      ? 'This is a real unit, and sending a tune has never been tried on one. Have the ignition on, the engine stopped, and a way to put the unit right with FT Manager if it goes wrong.'
      : 'This is the simulated unit: nothing real is written.'}</p>
    <p class="quiet"><b>Rehearse</b> does everything a sending does except write: FT Manager’s code prepares the tune, what the chosen slot holds is read,
      and the map in use is compared with this tune, parameter by parameter.</p>`,
  `<button class="ghost" data-do="close" type="button">Cancel</button>
    <button class="ghost" data-do="rehearse" type="button"${send.slot == null ? ' disabled' : ''} title="Reads only: nothing is written to the unit">Rehearse (reads only)</button>
    <button class="primary" data-do="start" type="button"${send.slot == null || !info.send.can ? ' disabled' : ''}${info.send.can ? '' : ' title="Writing to this unit is locked"'}>Send to map ${send.slot == null ? '' : send.slot + 1}</button>`);
}

async function start(rehearsal) {
  try {
    await post(rehearsal ? '/api/unit/rehearse' : '/api/unit/send', { slot: send.slot });
  } catch (error) {
    show(`<p><b>${rehearsal ? 'No rehearsal was made.' : 'Nothing was sent.'}</b> ${esc(error.message)}</p>`, '<button class="ghost" data-do="close" type="button">Close</button>');
    return;
  }
  watch();
}

const STAGES = { preparing: 'FT Manager’s own code is preparing what to send', 'keeping what the slot holds': 'Saving what the slot holds now',
  writing: 'Writing', 'reading back': 'Reading back and comparing',
  'reading the slot': 'Reading what the slot holds now', 'reading the map in use': 'Comparing the map in use with this tune' };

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
    show(`<p>${sending.rehearsal ? `Rehearsing the sending of <b>${esc(sending.file)}</b> to map ${sending.slot + 1}: reading only, nothing is written.`
      : `Sending <b>${esc(sending.file)}</b> to map ${sending.slot + 1}.`} Leave the unit switched on and the cable in.</p>
      <p class="send-stage">${esc(STAGES[sending.stage] || sending.stage)}${sending.total ? ` · ${sending.done} of ${sending.total}` : '…'}</p>
      <div class="send-bar"><i style="width:${(share * 100).toFixed(1)}%"></i></div>`, '');
  };
  clearInterval(send.timer);
  send.timer = setInterval(tick, 250);
  tick();
}

function listed(title, names) {
  return names.length ? `<p>${esc(title)} ${esc(names.slice(0, 8).join(', '))}${names.length > 8 ? ` and ${names.length - 8} more` : ''}.</p>` : '';
}

/** What came of a rehearsal: what could be read, and how the map in use compares with the tune. */
function rehearsed(sending) {
  const found = sending.result, slot = sending.slot + 1;
  const close = '<button class="ghost" data-do="close" type="button">Close</button>';
  if (!found) {
    show(`<p><b>No rehearsal could be made.</b> ${esc(sending.problem || '')}</p>`, close);
    return;
  }
  const used = found.in_use, all = found.read === found.total && !found.unread.length;
  const formats = found.tune_format && found.unit_format && found.tune_format !== found.unit_format
    ? ` The tune is in format ${found.tune_format} and FT Manager’s code rewrote it for the unit’s format ${found.unit_format}.` : '';
  const whole = used.same === used.compared;
  // every parameter the two slots both have reads the same: the same tune twice, or slots the unit does not keep apart
  const twins = found.in_both >= 20 && found.alike === found.in_both
    ? `<p class="send-warn"><b>Map ${slot} reads exactly like map ${used.slot + 1}</b> (${found.alike} parameters, every one the same). Either the two slots hold the same tune,
        or this unit does not keep its slots apart the way fttune takes it to, and then a sending could land on the map in use.
        Find out which on the unit’s own screen before sending anything.</p>` : '';
  show(`<p><b>${sending.problem ? 'The rehearsal stopped early.' : 'Rehearsed.'} Nothing was written.</b> ${esc(sending.problem || '')}</p>
    <p>FT Manager’s code would send ${found.total} parameters to map ${slot}.${formats}</p>
    <p><b>Map ${slot}</b>, where the tune would go: ${all ? `all ${found.total} could be read` : `${found.read} of ${found.total} could be read`}, which is what a sending saves first.${
  found.lacks ? ` Of ${found.lacks} of them the unit says that slot has none.` : ''}</p>
    ${listed('Could not be read:', found.unread)}${twins}
    <p><b>Map ${used.slot + 1}</b>, the one in use, against this tune: ${whole ? `all ${used.compared} parameters are the same` : `${used.same} of ${used.compared} parameters are the same`}.</p>
    ${listed('Different:', used.differing)}${listed('The unit has no such thing, so a sending leaves these out, as FT Manager does:', used.absent)}
    ${listed('Kept under a password by the unit, so not compared:', used.locked)}${listed('Could not be read:', used.unread)}
    <p class="quiet">If the unit runs this very tune, every parameter should be the same. One that is different then
      would also read back different after a real sending.</p>`, close);
}

function result(sending) {
  if (sending.rehearsal) { rehearsed(sending); return; }
  const found = sending.result, slot = sending.slot + 1;
  const kept = found && found.kept_in ? `<p class="quiet">What map ${slot} held before is kept in ${esc(found.kept_in)}.</p>` : '';
  const close = '<button class="ghost" data-do="close" type="button">Close</button>';
  if (!found || !found.complete) {
    show(`<p><b>The tune was not sent.</b> ${esc(sending.problem || '')}</p>${kept}`, close);
    return;
  }
  const skipped = listed('The unit says it has no such thing, so these were left out, as FT Manager leaves them out:', found.unknown);
  if (!found.verified) {
    show(`<p><b>Map ${slot} was written, but it could not all be confirmed.</b> ${found.written} of ${found.total} parameters were taken by the unit.</p>
      ${listed('Read back different from what was sent:', found.differing)}${listed('Could not be read back:', found.unread)}${skipped}
      <p>Do not select map ${slot} before this is understood. The unit still runs the map it ran before.</p>${kept}`, close);
    return;
  }
  send.sure = false;
  show(`<p><b>Map ${slot} now holds this tune.</b> All ${found.written} parameters were written, read back and found the same.</p>${skipped}
    <p>The unit still runs the map it ran before.</p>${kept}`,
  `${close}<button class="primary" data-do="use" data-slot="${sending.slot}" type="button">Make map ${slot} the one in use…</button>`);
}

async function use(button) {
  const slot = Number(button.dataset.slot);
  if (!send.sure) {                                         // the engine will run on it: it asks once more, in place
    send.sure = true;
    button.textContent = `The engine will run on map ${slot + 1} from then on. Press again`;
    return;
  }
  button.disabled = true;
  try {
    const answer = await post('/api/unit/activate', { slot });
    show(`<p><b>${answer.in_use === slot ? `The unit now runs map ${slot + 1}.` : `The unit took the request, but does not report map ${slot + 1} as in use yet.`}</b></p>`,
      '<button class="ghost" data-do="close" type="button">Close</button>');
  } catch (error) {
    show(`<p><b>The map in use was not changed.</b> ${esc(error.message)}</p>`, '<button class="ghost" data-do="close" type="button">Close</button>');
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
