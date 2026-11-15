// fttune, part of the page
// What a thing says about itself when the pointer rests on it, or it is reached with the keyboard: a note of FT
// Manager's, why a field is greyed, what a box holds. Anything with a data-tip has one. It lies over the page beside
// the thing, so nothing moves when it shows.

const DELAY = 350;                     // ms the pointer rests before it shows: passing over the page shows nothing

const tip = { box: null, on: null, timer: 0 };

function place(target) {
  const box = tip.box, at = target.getBoundingClientRect();
  box.textContent = target.dataset.tip;
  box.hidden = false;
  const wide = box.offsetWidth, high = box.offsetHeight, room = 8;
  const left = Math.max(room, Math.min(at.left, window.innerWidth - wide - room));
  const below = at.bottom + 6 + high <= window.innerHeight - room;
  box.style.left = `${left}px`;
  box.style.top = `${below ? at.bottom + 6 : Math.max(room, at.top - 6 - high)}px`;
}

function show(target, now = false) {
  clearTimeout(tip.timer);
  tip.on = target;
  if (now) place(target);
  else tip.timer = setTimeout(() => { if (tip.on === target && target.isConnected) place(target); }, DELAY);
}

export function hideTip() {
  clearTimeout(tip.timer);
  tip.on = null;
  if (tip.box) tip.box.hidden = true;
}

const holder = (node) => (node instanceof Element ? node.closest('[data-tip]') : null);

export function wireTips() {
  tip.box = document.createElement('div');
  tip.box.className = 'tip';
  tip.box.setAttribute('role', 'tooltip');
  tip.box.hidden = true;
  document.body.append(tip.box);
  document.addEventListener('pointerover', (event) => {
    const target = holder(event.target);
    if (target === tip.on) return;
    hideTip();
    if (target && target.dataset.tip) show(target);
  });
  document.addEventListener('pointerout', (event) => {
    if (tip.on && !tip.on.contains(event.relatedTarget)) hideTip();
  });
  // reached with the keyboard: at once, since the person is looking at it already
  document.addEventListener('focusin', (event) => {
    const target = holder(event.target);
    if (target && target.dataset.tip && target === event.target) show(target, true);
  });
  document.addEventListener('focusout', () => hideTip());
  document.addEventListener('pointerdown', (event) => {
    const target = holder(event.target);
    // a note's own mark shows it on a press too (a touch screen has no resting pointer); anything else hides it
    if (target && target.classList.contains('info')) show(target, true);
    else hideTip();
  });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && tip.on) hideTip(); });
  document.addEventListener('scroll', () => hideTip(), true);
}
