// fttune, part of the page
// The logs view: FT Manager log files, their channels stacked over one time axis.

import { $, api, app, esc, fmt, niceTicks, sized, withLanguage, withUnit } from './core.js';
import { t } from './i18n.js';
import { TAGS } from './tables.js';
import { busyWith, hideNotice, notify, openTuneFile } from './menu.js';
import { matches } from './search.js';
import { route } from './app.js';

export const LOG_FIRST = [24, 0, 1, 231, 55, 25];      // shown first when a log has them: speed, throttle, pressure, lambda, advance, injection

export const logs = { list: null, folder: null, file: null, summary: null, picked: [], range: null, series: [], strips: [], hover: null, drag: null, asked: 0 };

export function logMessage(text) {
  $('strips').hidden = true;
  $('log-tools').hidden = true;
  $('log-empty').hidden = !text;
  $('log-empty').textContent = text || '';
}

export async function openLogs(wanted) {
  if (!logs.list) {
    try {
      const listed = await api('/api/logs');
      logs.list = listed.logs;
      logs.folder = listed.folder;
    } catch {
      logs.list = [];
    }
    renderLogList();
  }
  const file = logs.list.some((entry) => entry.file === wanted) ? wanted : logs.file || (logs.list[0] && logs.list[0].file);
  if (!file) {
    $('log-title').textContent = t('Logs');
    $('log-sub').textContent = '';
    $('log-channels').innerHTML = '';
    logMessage(`${logs.folder ? t('There are no FT Manager log files (.ftml) in {folder}.', { folder: logs.folder }) : t('No folder of log files was given.')} ${
      t('Open one from the menu beside the name at the top, or drop it anywhere on this page.')}`);
    return;
  }
  if (file !== logs.file) await openLog(file); else drawStrips();
}

export function renderLogList() {
  $('log-list').innerHTML = logs.list.length ? `<h3>${t('Log files')} <span class="quiet">${logs.list.length}</span></h3>` + logs.list.map((entry) =>
    `<button type="button" data-file="${esc(entry.file)}"${entry.file === logs.file ? ' aria-current="true"' : ''}>${esc(entry.file.replace(/\.ftml$/i, ''))}` +
    `<small>${fmt(entry.bytes / 1e6, 1)} MB${entry.ecu ? ` \u00b7 ${t('from the ECU')}` : entry.added ? ` \u00b7 ${t('opened here')}` : ''}</small></button>`).join('') : '';
}

/** Hand log files picked or dropped on the page to the app, and show the last one. */
export async function addLogFiles(files) {
  const problems = [];
  if (!files.length) return;
  hideNotice();
  let last = null;
  await busyWith(files.length === 1 ? t('Opening {name}…', { name: files[0].name }) : t('Opening {count} log files…', { count: files.length }), async () => {
    for (const file of files) {
      try {
        const reply = await fetch(`/api/logs/add?name=${encodeURIComponent(file.name)}`,
          { method: 'POST', headers: withLanguage({ 'Content-Type': 'application/octet-stream' }), body: file });
        const answer = await reply.json();
        if (!reply.ok) throw new Error(answer.error || t('error {status}', { status: reply.status }));
        last = answer.file;
      } catch (error) {
        problems.push(error instanceof TypeError ? t('{name} could not be handed to fttune (is it still running?).', { name: file.name }) : `${error.message}.`);
      }
    }
  });
  if (problems.length) notify(problems.join(' '));
  if (!last && !problems.length) return;
  logs.list = null;                                    // the list has changed: fetch it again
  if (last) logs.file = null;
  const target = last ? `#logs/${encodeURIComponent(last)}` : '#logs';
  if (window.location.hash === target) route(); else window.location.hash = target;
}

export async function openLog(file) {
  logs.file = file;
  logs.summary = null;
  logs.series = [];
  renderLogList();
  $('log-title').textContent = file.replace(/\.ftml$/i, '');
  $('log-sub').textContent = t('Reading the log…');
  logMessage('');
  let summary;
  try {
    summary = await api(`/api/log?file=${encodeURIComponent(file)}`);
  } catch (error) {
    if (logs.file === file) {
      $('log-sub').textContent = '';
      logMessage(t('This log could not be read: {why}.', { why: error.message }));
    }
    return;
  }
  if (logs.file !== file) return;                      // another log was picked meanwhile
  logs.summary = summary;
  const sampled = summary.channels.filter((channel) => channel.samples);
  const has = new Set(sampled.map((channel) => channel.id));
  logs.picked = LOG_FIRST.filter((id) => has.has(id));
  if (!logs.picked.length) logs.picked = sampled.filter((channel) => channel.kind === 'analog').slice(0, 4).map((channel) => channel.id);
  const [from, to] = summary.run;
  logs.range = to > from ? [Math.max(from, summary.start_s), Math.min(to, summary.end_s)] : [summary.start_s, summary.end_s];
  $('log-sub').textContent = logFacts(summary);
  renderLogChannels();
  await fetchLogSeries();
}

/** The line under a log's title: what recorded it, when, how long, with which tune. A log read out of an ECU's own
 memory holds no clock time: its time is when it was read out, and what made the file is fttune, not FT Manager. */
export function logFacts(summary) {
  const when = summary.recorded && summary.recorded.slice(0, 16);
  return [summary.unit, !summary.from_ecu && summary.firmware && t('firmware {version}', { version: summary.firmware }),
    when && (summary.from_ecu ? t('read from the ECU {when}', { when }) : t('recorded {when}', { when })),
    `${fmt(summary.duration_s, 1)} s`, summary.tune && t('tune “{name}”', { name: summary.tune })].filter(Boolean).join(' · ');
}

export function renderLogChannels() {
  const summary = logs.summary;
  if (!summary) { $('log-channels').innerHTML = ''; return; }
  const filter = $('log-search').value.trim().toLowerCase();
  const picked = new Set(logs.picked);
  const row = (channel) => `<label title="${t('{key}, channel {id}, every {ms} ms', { key: esc(channel.key), id: channel.id, ms: channel.every_ms })}">
    <input type="checkbox" value="${channel.id}"${picked.has(channel.id) ? ' checked' : ''}>
    <span class="name">${esc(channel.label)}${channel.hidden ? TAGS.extra : ''}</span><span class="more">${esc(channel.unit)}</span></label>`;
  const wanted = summary.channels.filter((channel) => channel.samples && matches(filter, [channel.label, channel.key], channel.hidden ? ['extra'] : []));
  const measured = wanted.filter((channel) => channel.kind === 'analog'), flags = wanted.filter((channel) => channel.kind !== 'analog');
  $('log-channels').innerHTML = (measured.length ? `<h3>${t('Measured')} <span class="quiet">${measured.length}</span></h3>${measured.map(row).join('')}` : '') +
    (flags.length ? `<h3>${t('Switches and states')} <span class="quiet">${flags.length}</span></h3>${flags.map(row).join('')}` : '') ||
    `<p class="sub" style="padding:12px 8px">${t('No channel matches.')}</p>`;
}

export async function fetchLogSeries() {
  const summary = logs.summary;
  if (!summary) return;
  if (!logs.picked.length) {
    logs.series = [];
    logMessage(t('Tick a channel on the left to see it.'));
    return;
  }
  $('strips').hidden = false;
  const width = Math.max(300, $('strips').clientWidth - 28);
  const asked = logs.asked += 1;
  const [from, to] = logs.range;
  let answer;
  try {
    answer = await api(`/api/log/series?file=${encodeURIComponent(logs.file)}&channels=${logs.picked.join(',')}&start=${from}&end=${to}&points=${Math.round(width * 2)}`);
  } catch (error) {
    if (asked === logs.asked) logMessage(t('The readings could not be fetched: {why}.', { why: error.message }));
    return;
  }
  if (asked !== logs.asked) return;                    // a newer question is on its way
  logs.series = answer.series;
  const decimals = new Map(summary.channels.map((channel) => [channel.id, channel.decimals]));
  $('strips').innerHTML = logs.series.map((series) => `<div class="strip${series.kind === 'analog' ? '' : ' flag'}"><div class="head">
    <span class="label">${esc(series.label)}</span><span class="unit">${esc(series.unit)}</span>
    <span class="span">${series.samples ? t('{low} to {high}', { low: fmt(series.min, decimals.get(series.id)), high: fmt(series.max, decimals.get(series.id)) }) : t('nothing recorded here')}</span>
    <span class="now"></span></div><canvas></canvas></div>`).join('') + '<div class="time-axis"><canvas></canvas></div>';
  const nodes = [...$('strips').querySelectorAll('.strip')];
  logs.strips = logs.series.map((series, i) => ({ series, decimals: decimals.get(series.id) || 0, canvas: nodes[i].querySelector('canvas'), now: nodes[i].querySelector('.now') }));
  logs.axis = $('strips').querySelector('.time-axis canvas');
  $('log-tools').hidden = false;
  $('log-empty').hidden = true;
  $('log-range').textContent = t('{low} to {high}', { low: `${fmt(from, 2)} s`, high: `${fmt(to, 2)} s` });
  const [runFrom, runTo] = summary.run;
  $('log-run').hidden = !(runTo > runFrom);
  drawStrips();
}

/** The reading nearest in time to a moment. */
export function nearest(seconds, moment) {
  let low = 0, high = seconds.length - 1;
  while (high - low > 1) {
    const middle = (low + high) >> 1;
    if (seconds[middle] <= moment) low = middle; else high = middle;
  }
  return high > low && Math.abs(seconds[high] - moment) < Math.abs(seconds[low] - moment) ? high : low;
}

export function drawStrips() {
  if (app.view !== 'logs' || !logs.range || !logs.strips.length || $('strips').hidden) return;
  const [from, to] = logs.range, colours = app.colours;
  const { ticks, decimals: tickDecimals } = niceTicks(from, to, 8);
  const inside = ticks.filter((tick) => tick >= from && tick <= to);
  for (const strip of logs.strips) {
    const { ctx, width, height } = sized(strip.canvas);
    const series = strip.series, x = (moment) => (moment - from) / (to - from) * width;
    ctx.lineWidth = 1;
    ctx.strokeStyle = colours.grid;
    ctx.beginPath();
    for (const tick of inside) { ctx.moveTo(Math.round(x(tick)) + 0.5, 0); ctx.lineTo(Math.round(x(tick)) + 0.5, height); }
    ctx.stroke();
    strip.now.textContent = '';
    if (!series.samples) continue;
    const flat = series.max === series.min;
    const y = (value) => (flat ? height / 2 : height - 5 - (height - 10) * (value - series.min) / (series.max - series.min));
    const steps = series.kind !== 'analog';
    ctx.beginPath();
    series.seconds.forEach((moment, i) => {
      if (i === 0) { ctx.moveTo(x(moment), y(series.values[i])); return; }
      if (steps) ctx.lineTo(x(moment), y(series.values[i - 1]));       // a switch holds its state until it changes
      ctx.lineTo(x(moment), y(series.values[i]));
    });
    ctx.strokeStyle = colours.mark;
    ctx.lineWidth = 2;
    ctx.lineJoin = ctx.lineCap = 'round';
    ctx.stroke();
    if (logs.drag) {
      const a = x(Math.min(logs.drag.from, logs.drag.to)), b = x(Math.max(logs.drag.from, logs.drag.to));
      ctx.fillStyle = colours.wash;
      ctx.fillRect(a, 0, b - a, height);
    } else if (logs.hover != null) {
      const index = nearest(series.seconds, logs.hover);
      const px = x(logs.hover);
      ctx.strokeStyle = colours.axis;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(px) + 0.5, 0);
      ctx.lineTo(Math.round(px) + 0.5, height);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(x(series.seconds[index]), y(series.values[index]), 4, 0, Math.PI * 2);
      ctx.fillStyle = colours.mark;
      ctx.fill();
      ctx.strokeStyle = colours.surface;
      ctx.lineWidth = 2;
      ctx.stroke();
      strip.now.textContent = t('{value} at {time} s', { value: withUnit(fmt(series.values[index], strip.decimals), series.unit), time: fmt(series.seconds[index], 2) });
    }
  }
  const { ctx, width } = sized(logs.axis);
  ctx.fillStyle = colours.muted;
  ctx.font = '11px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.textBaseline = 'middle';
  for (const tick of inside) {
    const px = (tick - from) / (to - from) * width;
    ctx.textAlign = px < 16 ? 'left' : px > width - 16 ? 'right' : 'center';
    ctx.fillText(`${fmt(tick, tickDecimals)} s`, px, 12);
  }
}

export function logMoment(event) {
  const first = logs.strips[0];
  if (!first || !logs.range) return null;
  const box = first.canvas.getBoundingClientRect();
  const share = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
  return logs.range[0] + share * (logs.range[1] - logs.range[0]);
}

export function setLogRange(from, to) {
  const summary = logs.summary;
  if (!summary) return;
  const a = Math.max(summary.start_s, Math.min(from, to)), b = Math.min(summary.end_s, Math.max(from, to));
  if (b - a < 0.02) return;                            // nothing to see in less than a couple of readings
  logs.range = [a, b];
  logs.hover = null;
  fetchLogSeries();
}

export function wireLogs() {
  // a file dropped anywhere on the page is taken as a log (and the browser is kept from opening it itself)
  window.addEventListener('dragover', (event) => { event.preventDefault(); document.body.classList.add('dropping'); });
  window.addEventListener('dragleave', (event) => { if (!event.relatedTarget) document.body.classList.remove('dropping'); });
  window.addEventListener('drop', (event) => {
    event.preventDefault();
    document.body.classList.remove('dropping');
    const files = event.dataTransfer ? [...event.dataTransfer.files] : [];
    const tune = files.find((file) => /\.ftm$/i.test(file.name));       // a tune goes to the tables, anything else is taken as a log
    if (tune) openTuneFile(tune);
    const rest = files.filter((file) => file !== tune);
    if (rest.length) addLogFiles(rest);
  });
  $('log-list').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-file]');
    if (button) window.location.hash = `#logs/${encodeURIComponent(button.dataset.file)}`;
  });
  $('log-search').addEventListener('input', renderLogChannels);
  $('log-channels').addEventListener('change', (event) => {
    const id = Number(event.target.value);
    logs.picked = event.target.checked ? [...logs.picked, id] : logs.picked.filter((other) => other !== id);
    fetchLogSeries();
  });
  $('log-run').addEventListener('click', () => logs.summary && setLogRange(logs.summary.run[0], logs.summary.run[1]));
  $('log-whole').addEventListener('click', () => logs.summary && setLogRange(logs.summary.start_s, logs.summary.end_s));
  const strips = $('strips');
  strips.addEventListener('mousemove', (event) => {
    const moment = logMoment(event);
    if (logs.drag) logs.drag.to = moment; else logs.hover = moment;
    drawStrips();
  });
  strips.addEventListener('mouseleave', () => { logs.hover = null; logs.drag = null; drawStrips(); });
  strips.addEventListener('mousedown', (event) => {
    const moment = logMoment(event);
    if (moment == null || event.button !== 0) return;
    logs.drag = { from: moment, to: moment };
    event.preventDefault();
  });
  strips.addEventListener('mouseup', () => {
    const drag = logs.drag;
    logs.drag = null;
    if (drag && Math.abs(drag.to - drag.from) > (logs.range[1] - logs.range[0]) * 0.01) setLogRange(drag.from, drag.to); else drawStrips();
  });
  strips.addEventListener('dblclick', () => logs.summary && setLogRange(logs.summary.start_s, logs.summary.end_s));
}

// ---- search everything ---------------------------------------------------------------------------
