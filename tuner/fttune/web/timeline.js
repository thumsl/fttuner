// fttune, part of the page
// What the Scope view and the Logs view both use to move about a recording laid along time: round marks along an
// axis, what a turn of the wheel asks for, and where on the strip of the whole a press falls.

/** Round steps (1, 2 or 5 times a power of ten) for about ``about`` marks along ``length``. */
export function marks(from, length, about) {
  const rough = length / about, power = 10 ** Math.floor(Math.log10(rough)), part = rough / power;
  const step = power * (part < 1.5 ? 1 : part < 3.5 ? 2 : part < 7.5 ? 5 : 10);
  const found = [];
  for (let at = Math.ceil(from / step - 1e-9) * step; at <= from + length + step * 1e-6; at += step) found.push(at);
  return { found, decimals: Math.max(0, Math.min(4, -Math.floor(Math.log10(step) + 1e-9))) };
}

/** What a turn of the wheel asks for: {sideways: pixels to move} for a sideways one, else {times: how much more to
 *  show (less than 1: closer)}. A mouse wheel that counts lines counts 16 pixels a line; a pinch (Ctrl) goes faster. */
export function wheelSays(event) {
  const pixels = event.deltaMode === 1 ? 16 : 1;
  if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) return { sideways: event.deltaX * pixels };
  return { times: Math.exp(event.deltaY * pixels * (event.ctrlKey ? 0.012 : 0.0025)) };
}

/** Where a press at ``px`` falls on the strip of the whole, whose part shown runs from ``from`` to ``to`` px: on an
 *  edge of it ("from", "to"), inside it ("slide"), or beside it ("jump"). */
export function grip(px, from, to) {
  return Math.abs(px - from) <= 5 ? 'from' : Math.abs(px - to) <= 5 ? 'to' : px > from && px < to ? 'slide' : 'jump';
}

/** The cursor that says what a press there does. */
export const gripCursor = (how) => (how === 'from' || how === 'to' ? 'ew-resize' : how === 'slide' ? 'grab' : 'pointer');
