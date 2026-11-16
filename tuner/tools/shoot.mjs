// Drive the page in a headless Chrome, as a person would: open it, press and drag and type, take screenshots,
// and report what the console complained of. This is how a change to fttune/web is looked at before it is shown.
//
//   node tools/shoot.mjs scenario.json        (Chrome is looked for where macOS has it; CHROME=/path names another)
//
// scenario.json: {"shots": [{"url", "width": 1512, "height": 900, "dark": false, "wait": 2500 (ms after loading),
//                            "out": "file.png" (optional), "name", "steps": [...]}]}
// A step is one of:
//   "an expression"                     run in the page; what it gives is printed (a promise is waited for)
//   400                                 wait so many ms
//   {"mouse": "#selector", "clicks": 1, "modifiers": 0}       a real press and release in its middle
//   {"hover": "#selector"}              the pointer moved to its middle, and nothing pressed
//   {"wheel": "#selector", "dy": 120, "dx": 0, "at": 0.5}   a turn of the wheel over it (at that share of its width)
//   {"drag": ["#from", "#to" or [dx, dy]], "hold": ms, "keep": true (do not let go), "release": true (let go only)}
//   {"key": "v" or "Enter", "modifiers": 0}    one key (Enter, Escape, Tab, Backspace and what can be typed;
//                                              for arrows dispatch a KeyboardEvent on document.body in an expression)
//   {"type": "1.05"}                    text as the keyboard would leave it
//   {"files": ["#input", "/path", ...]} pick files in a file input
// modifiers: Alt 1, Ctrl 2, Command 4, Shift 8, added up. One line of JSON is printed for each shot:
// {"shot", "results": [what the expressions gave], "problems": [console errors, exceptions, steps that failed]}.
// It ends with 1 if any shot had a problem. Point it at an instance started with --demo, never at a real ECU's.
// All shots are taken in one tab, one after the other. An address that differs from the one before only after
// its "#" does not load the page again (what was ticked, the language and the like stay as the last shot left
// them): put a "?n=2" before the "#" for a shot that is to begin with a page freshly loaded.
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const scenario = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const port = 9300 + Math.floor(Math.random() * 500);
const chrome = spawn(process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', [
  '--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), 'shoot-'))}`,
  '--no-first-run', '--no-default-browser-check', ...(process.env.SHOW_SCROLLBARS ? [] : ['--hide-scrollbars']), '--force-device-scale-factor=2', 'about:blank',
], { stdio: 'ignore' });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function target() {
  for (let i = 0; i < 100; i += 1) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = list.find((t) => t.type === 'page');
      if (page) return page.webSocketDebuggerUrl;
    } catch { /* not up yet */ }
    await sleep(100);
  }
  throw new Error('Chrome did not start');
}

let failed = false;
try {
  const socket = new WebSocket(await target());
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  let next = 1;
  const waiting = new Map(), problems = [];
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id && waiting.has(message.id)) { waiting.get(message.id)(message); waiting.delete(message.id); }
    if (message.method === 'Runtime.exceptionThrown') problems.push('exception: ' + (message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text));
    if (message.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(message.params.type)) problems.push('console.' + message.params.type + ': ' + message.params.args.map((a) => a.value ?? a.description).join(' '));
    if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') problems.push('log: ' + message.params.entry.text + ' ' + (message.params.entry.url || ''));
  };
  const send = (method, params = {}) => new Promise((resolve) => { const id = next++; waiting.set(id, resolve); socket.send(JSON.stringify({ id, method, params })); });
  await send('Runtime.enable'); await send('Page.enable'); await send('Log.enable'); await send('DOM.enable');
  for (const shot of scenario.shots) {
    problems.length = 0;
    await send('Emulation.setDeviceMetricsOverride', { width: shot.width || 1512, height: shot.height || 900, deviceScaleFactor: 2, mobile: false });
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: shot.dark ? 'dark' : 'light' }] });
    if (shot.url) { await send('Page.navigate', { url: shot.url }); await sleep(shot.wait || 2500); }
    const results = [];
    for (const step of shot.steps || []) {
      if (typeof step === 'number') { await sleep(step); continue; }
      const middle = async (selector) => {
        const at = await send('Runtime.evaluate', { expression: `(() => { const e = document.querySelector(${JSON.stringify(selector)}); if (!e) return null; e.scrollIntoView({block: 'nearest', inline: 'nearest'}); const b = e.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; })()`, returnByValue: true });
        return at.result.result.value;
      };
      if (typeof step === 'object' && step.mouse) {      // {mouse: selector, modifiers?, clicks?}: real presses and releases at its middle
        const point = await middle(step.mouse), modifiers = step.modifiers || 0;      // modifiers: Alt 1, Ctrl 2, Command 4, Shift 8
        if (!point) { problems.push('nothing to click: ' + step.mouse); continue; }
        await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: point[0], y: point[1], button: 'none', modifiers });
        for (let count = 1; count <= (step.clicks || 1); count += 1) {
          for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', { type, x: point[0], y: point[1], button: 'left', buttons: type === 'mousePressed' ? 1 : 0, clickCount: count, modifiers });
        }
        continue;
      }
      if (typeof step === 'object' && step.wheel) {      // {wheel: selector, dy, dx, at: 0.25 (across it, from its left)}: a turn of the wheel there
        const box = await send('Runtime.evaluate', { expression: `(() => { const e = document.querySelector(${JSON.stringify(step.wheel)}); if (!e) return null; const b = e.getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; })()`, returnByValue: true });
        const found = box.result.result.value;
        if (!found) { problems.push('nothing to turn the wheel over: ' + step.wheel); continue; }
        const x = found[0] + found[2] * (step.at ?? 0.5), y = found[1] + found[3] / 2;
        await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none' });
        await send('Input.dispatchMouseEvent', { type: 'mouseWheel', x, y, deltaX: step.dx || 0, deltaY: step.dy || 0 });
        continue;
      }
      if (typeof step === 'object' && step.hover) {      // {hover: selector}: the pointer comes to rest on it
        const point = await middle(step.hover);
        if (!point) { problems.push('nothing to hover: ' + step.hover); continue; }
        await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: point[0], y: point[1], button: 'none' });
        continue;
      }
      if (typeof step === 'object' && step.drag) {       // {drag: [from, to], modifiers?}: press on one, move to the other, let go
        const from = await middle(step.drag[0]), modifiers = step.modifiers || 0;
        const to = Array.isArray(step.drag[1]) ? (from && [from[0] + step.drag[1][0], from[1] + step.drag[1][1]]) : await middle(step.drag[1]);      // a place, or so many pixels away
        if (!from || !to) { problems.push('nothing to drag: ' + step.drag.join(' -> ')); continue; }
        if (step.release) { await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: from[0], y: from[1], button: 'left', buttons: 0, clickCount: 1, modifiers }); continue; }
        await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: from[0], y: from[1], button: 'none', modifiers });
        await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: from[0], y: from[1], button: 'left', buttons: 1, clickCount: 1, modifiers });
        for (let i = 1; i <= 8; i += 1) await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: from[0] + (to[0] - from[0]) * i / 8, y: from[1] + (to[1] - from[1]) * i / 8, button: 'left', buttons: 1, modifiers });
        if (step.hold) { await sleep(step.hold); }
        if (!step.keep) await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: to[0], y: to[1], button: 'left', buttons: 0, clickCount: 1, modifiers });
        continue;
      }
      if (typeof step === 'object' && (step.key || step.type)) {     // {key: 'v' | 'Enter', modifiers?} one key; {type: '1.05'} several
        const special = { Enter: [13, '\r'], Escape: [27, ''], Tab: [9, ''], Backspace: [8, ''] };
        if (step.type) { await send('Input.insertText', { text: step.type }); continue; }      // typed text, as the keyboard would leave it
        const punctuation = { '.': 190, ',': 188, '-': 189, '=': 187, '+': 187, '*': 56, '/': 191 };
        for (const key of [step.key]) {
          const modifiers = step.modifiers || 0, commanded = Boolean(modifiers & 6);
          const code = special[key] ? special[key][0] : punctuation[key] || key.toUpperCase().charCodeAt(0);
          const text = special[key] ? special[key][1] : (commanded ? '' : key);
          const params = { key, modifiers, windowsVirtualKeyCode: code, nativeVirtualKeyCode: code };
          await send('Input.dispatchKeyEvent', { type: text ? 'keyDown' : 'rawKeyDown', text, unmodifiedText: text, ...params });
          await send('Input.dispatchKeyEvent', { type: 'keyUp', ...params });
        }
        continue;
      }
      if (typeof step === 'object') {                    // {files: [selector, path, ...]}: pick files in a file input
        const doc = await send('DOM.getDocument');
        const node = await send('DOM.querySelector', { nodeId: doc.result.root.nodeId, selector: step.files[0] });
        await send('DOM.setFileInputFiles', { nodeId: node.result.nodeId, files: step.files.slice(1) });
        continue;
      }
      const reply = await send('Runtime.evaluate', { expression: step, awaitPromise: true, returnByValue: true });
      if (reply.result.exceptionDetails) { problems.push('step failed: ' + step + ' -> ' + (reply.result.exceptionDetails.exception?.description || reply.result.exceptionDetails.text)); }
      else if (reply.result.result.value !== undefined) results.push(reply.result.result.value);
    }
    if (shot.out) {
      const image = await send('Page.captureScreenshot', { format: 'png' });
      writeFileSync(shot.out, Buffer.from(image.result.data, 'base64'));
    }
    console.log(JSON.stringify({ shot: shot.out || shot.name, results, problems: [...problems] }));
    if (problems.length) failed = true;
  }
  socket.close();
} finally {
  chrome.kill();
}
process.exit(failed ? 1 : 0);
