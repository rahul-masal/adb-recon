'use strict';
// adb-recon dashboard. Names and text from the device only ever become text nodes
// or properties (see h()), never markup.
const $ = (sel, root = document) => root.querySelector(sel);
const SVG = 'http://www.w3.org/2000/svg';
const TITLES = {overview: 'Overview', screen: 'Screen', files: 'Files', gallery: 'Gallery', apps: 'Apps',
  processes: 'Processes', logcat: 'Logs', terminal: 'Terminal', report: 'Bug report', devices: 'Connections'};
const S = {devices: [], serial: '', view: '', status: {}, cleanup: [], run: 0, path: '/sdcard', term: [], history: []};

// ---- building blocks -------------------------------------------------------
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k === 'width_') el.style.width = v;
    else if (k in el && typeof v !== 'string') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat().filter(x => x !== null && x !== undefined && x !== false));
  return el;
}
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}
const icon = name => s('svg', {class: 'icon', 'aria-hidden': 'true'}, s('use', {href: '#i-' + name}));
const btn = (label, onclick, {ic, cls = '', ...rest} = {}) =>
  h('button', {class: 'btn ' + cls, type: 'button', onclick, ...rest}, ic && icon(ic), label);
const iconBtn = (label, ic, onclick, cls = 'ghost') =>
  h('button', {class: 'btn icon-only ' + cls, type: 'button', 'aria-label': label, title: label, onclick}, icon(ic));
const field = (label, input, cls = '') => h('label', {class: 'field ' + cls}, label, input);
const empty = (title, text, ic, ...more) => h('div', {class: 'empty'}, icon(ic), h('h2', {}, title), h('p', {}, text), ...more);
const details = rows => h('dl', {}, rows.filter(r => r[1]).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]));

function toast(text, kind = '') {
  const el = h('div', {class: 'toast ' + kind}, kind && h('b', {}, kind === 'bad' ? '✕' : '✓'), h('span', {}, text));
  $('#toasts').append(el);
  setTimeout(() => el.remove(), kind === 'bad' ? 8000 : 4500);
}
const fail = e => { if (e.message !== 'cancelled') toast(e.message, 'bad'); };
// Run an action from a button: disable it meanwhile and show any error.
const act = fn => async ev => {
  const b = ev && ev.currentTarget;
  if (b && 'disabled' in b) b.disabled = true;
  try { await fn(ev); } catch (e) { fail(e); } finally { if (b) b.disabled = false; }
};
function segmented(options, value, onchange) {
  const box = h('div', {class: 'seg'});
  options.forEach(([id, label]) => box.append(h('button', {type: 'button', 'aria-pressed': String(id === value), onclick: ev => {
    [...box.children].forEach(c => c.setAttribute('aria-pressed', String(c === ev.currentTarget)));
    onchange(id);
  }}, label)));
  return box;
}

const size = n => {
  if (n === null || n === undefined) return '';
  let i = 0;
  while (n >= 1000 && i < 4) { n /= 1000; i++; }
  return (i && n < 10 ? n.toFixed(1) : Math.round(n)) + ' ' + ['B', 'kB', 'MB', 'GB', 'TB'][i];
};
const when = t => t ? new Date(t * 1000).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'}) : '';
const base = p => p.split('/').filter(Boolean).pop() || '/';
const join = (dir, name) => (dir === '/' ? '' : dir.replace(/\/+$/, '')) + '/' + name;
const isImage = name => /\.(jpe?g|png|gif|webp|bmp)$/i.test(name);
const isText = name => /\.(txt|log|csv|json|xml|md|html?|ini|conf|cfg|prop|ya?ml|sh|py|js|css|srt)$/i.test(name);

// ---- server ----------------------------------------------------------------
const url = (path, params) => path + '?' + new URLSearchParams(params);
async function call(path, init) {
  let r;
  try { r = await fetch(path, init); } catch (e) { throw new Error('Cannot reach adb-recon. Is it still running?'); }
  const body = await r.json().catch(() => ({}));
  if (!r.ok || body.error) throw Object.assign(new Error(body.error || 'HTTP ' + r.status), {body});
  return body;
}
const get = (path, params) => call(url('/api/' + path, {serial: S.serial, ...params}));
const post = (path, body) => call('/api/' + path, {method: 'POST', headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({serial: S.serial, ...body})});
// If the server's public-address guard objects, ask, then retry with consent.
async function guarded(path, body) {
  try { return await post(path, body); } catch (e) {
    if (!e.body || !e.body.needs_confirm) throw e;
    if (!await ask('Connect over the internet?', e.message, 'Connect anyway', true)) throw new Error('cancelled');
    return post(path, {...body, allow_public: true});
  }
}
function send(path, params, file, onprogress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('POST', url('/api/' + path, {serial: S.serial, ...params}));
    x.setRequestHeader('Content-Type', 'application/octet-stream');
    x.upload.onprogress = e => onprogress && e.lengthComputable && onprogress(e.loaded / e.total);
    x.onerror = () => reject(new Error('Upload failed: connection lost'));
    x.onload = () => {
      let j = {};
      try { j = JSON.parse(x.responseText); } catch (e) { /* handled below */ }
      if (x.status >= 400 || j.error) reject(new Error(j.error || 'HTTP ' + x.status)); else resolve(j);
    };
    x.send(file);
  });
}
const fileUrl = (path, download) => url('/api/file', {serial: S.serial, path, ...(download ? {download: 1} : {})});
function save(href, name) { const a = h('a', {href, download: name || ''}); document.body.append(a); a.click(); a.remove(); }
function saveText(name, text, type = 'text/plain') {
  const u = URL.createObjectURL(new Blob([text], {type}));
  save(u, name);
  setTimeout(() => URL.revokeObjectURL(u), 5000);
}

// ---- dialogs ---------------------------------------------------------------
function dialog(title, body, buttons, cls = '') {
  return new Promise(resolve => {
    const d = h('dialog', {class: cls, 'aria-label': title}, h('form', {method: 'dialog'}, title && h('h2', {}, title), h('div', {class: 'body'}, body),
      h('div', {class: 'foot'}, buttons.map(([label, value, c]) => h('button', {class: 'btn ' + (c || ''), value}, label)))));
    d.addEventListener('close', () => { d.remove(); resolve(d.returnValue); });
    document.body.append(d);
    d.showModal();
  });
}
const ask = async (title, text, yes, danger) =>
  await dialog(title, text, [['Cancel', ''], [yes, 'yes', danger ? 'danger solid' : 'primary']]) === 'yes';
async function prompt_(title, label, value = '', yes = 'Save') {
  const input = h('input', {value, required: true});
  const p = dialog(title, field(label, input), [['Cancel', ''], [yes, 'yes', 'primary']]);
  // Enter should confirm, not press the first button (Cancel).
  input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); input.closest('dialog').close('yes'); } });
  input.focus(); input.select();
  return await p === 'yes' ? input.value.trim() : '';
}
function lightbox(paths, at) {
  const img = h('img', {alt: ''}), name = h('span', {class: 'grow'});
  const show = i => { at = (i + paths.length) % paths.length; img.src = fileUrl(paths[at]); img.alt = name.textContent = base(paths[at]); };
  const d = h('dialog', {class: 'lightbox', 'aria-label': 'Photo'}, h('div', {class: 'bar'}, name,
    iconBtn('Previous', 'prev', () => show(at - 1)), iconBtn('Next', 'next', () => show(at + 1)),
    iconBtn('Download', 'download', () => save(fileUrl(paths[at], true))), iconBtn('Close', 'close', () => d.close())), img);
  d.addEventListener('keydown', e => { if (e.key === 'ArrowLeft') show(at - 1); if (e.key === 'ArrowRight') show(at + 1); });
  d.addEventListener('click', e => { if (e.target === d) d.close(); });
  d.addEventListener('close', () => d.remove());
  document.body.append(d); show(at); d.showModal();
}

// A box for one installed app, with suggestions and a shortcut to the app on screen.
function appPicker(onchange) {
  const id = 'apps-' + Math.random().toString(36).slice(2), options = h('datalist', {id});
  const input = h('input', {type: 'search', list: id, placeholder: 'Any app', 'aria-label': 'App', autocomplete: 'off', spellcheck: false, onchange});
  get('apps', {system: 0}).then(r => options.append(...r.packages.map(p => h('option', {value: p})))).catch(() => {});
  const current = btn('App on screen', act(async () => {
    const {package: pkg} = await get('foreground');
    if (!pkg) throw new Error('No app is open on the phone right now');
    input.value = pkg; await onchange();
  }));
  return {input, options, current, value: () => input.value.trim()};
}

// ---- live line chart ---------------------------------------------------------
function lineChart(series, fmt, fixedMax) {
  const box = h('div', {class: 'chart'}), svg = s('svg', {role: 'img'}), tip = h('div', {class: 'tip', hidden: true});
  box.append(svg, tip);
  const N = 60, L = 58, R = 8, T = 8, B = 20, H = 170;
  let pts = [], hover = null;
  function draw() {
    const W = box.clientWidth || 500;
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.replaceChildren();
    const peak = Math.max(1, ...pts.flatMap(p => p.v));
    const step = 10 ** Math.floor(Math.log10(peak));
    const max = fixedMax || [1, 2, 4, 5, 8, 10].map(k => k * step).find(v => v >= peak);
    const x = i => L + (W - L - R) * (N - pts.length + i) / (N - 1), y = v => T + (H - T - B) * (1 - v / max);
    [0, .5, 1].forEach(f => svg.append(s('line', {class: 'grid', x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}),
      s('text', {x: L - 8, y: y(max * f) + 4, 'text-anchor': 'end'}, fmt(max * f))));
    svg.append(s('text', {x: L, y: H - 2}, '2 min ago'), s('text', {x: W - R, y: H - 2, 'text-anchor': 'end'}, 'now'));
    if (pts.length < 2) { svg.append(s('text', {x: (W + L) / 2, y: H / 2 - 6, 'text-anchor': 'middle'}, 'Collecting data…')); return; }
    series.forEach((name, k) => {
      const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(p.v[k]).toFixed(1)}`).join('');
      if (series.length === 1) svg.append(s('path', {class: 'wash', d: `${d}L${x(pts.length - 1)} ${y(0)}L${x(0)} ${y(0)}Z`}));
      svg.append(s('path', {class: `line c${k + 1}`, d}));
    });
    svg.setAttribute('aria-label', series.map((n, k) => `${n}: ${fmt(pts[pts.length - 1].v[k])}`).join(', '));
    tip.hidden = hover === null;
    if (hover !== null) {
      const i = Math.max(0, Math.min(pts.length - 1, Math.round((hover - L) / (W - L - R) * (N - 1)) - (N - pts.length)));
      svg.append(s('line', {class: 'cross', x1: x(i), x2: x(i), y1: T, y2: H - B}));
      tip.replaceChildren(h('strong', {}, new Date(pts[i].t).toLocaleTimeString()), ...series.map((n, k) => h('div', {}, h('i', {class: 'key k' + (k + 1)}), `${n}: ${fmt(pts[i].v[k])}`)));
      const right = x(i) > W / 2;
      tip.style.left = right ? 'auto' : x(i) + 10 + 'px';
      tip.style.right = right ? W - x(i) + 10 + 'px' : 'auto';
    }
  }
  svg.addEventListener('pointermove', e => { hover = e.clientX - svg.getBoundingClientRect().left; draw(); });
  svg.addEventListener('pointerleave', () => { hover = null; draw(); });
  const ro = new ResizeObserver(draw);
  ro.observe(box);
  S.cleanup.push(() => ro.disconnect());
  return {el: box, points: () => pts, push(...v) { pts = [...pts, {t: Date.now(), v}].slice(-N); draw(); }};
}

// Repeat an async job while the view is open and the tab is visible; never overlaps itself.
function every(ms, job) {
  let timer, stopped = false;
  const loop = async () => {
    if (!document.hidden) try { await job(); } catch (e) { /* the next round may work */ }
    if (!stopped) timer = setTimeout(loop, ms);
  };
  loop();
  S.cleanup.push(() => { stopped = true; clearTimeout(timer); });
}

// ---- overview ------------------------------------------------------------------
async function overview(root) {
  const o = await get('overview');
  const device = S.devices.find(d => d.serial === S.serial) || {};
  const tile = (label, ic) => {
    const value = h('div', {class: 'value'}, '–'), bar = h('i', {width_: '0'}), meter = h('div', {class: 'meter'}, bar), note = h('div', {class: 'small muted'}, ' ');
    return {el: h('div', {class: 'card tile'}, h('div', {class: 'label'}, icon(ic), label), value, meter, note),
      set(pct, text, sub, level = '') { value.textContent = text; bar.style.width = Math.max(0, Math.min(100, pct)) + '%'; meter.className = 'meter ' + level; note.textContent = sub; }};
  };
  const battery = tile('Battery', 'battery'), storage = tile('Storage', 'storage'), memory = tile('Memory', 'memory'), cpu = tile('CPU', 'cpu');
  const cpuChart = lineChart(['CPU'], v => Math.round(v) + '%', 100), netChart = lineChart(['Download', 'Upload'], v => size(v) + '/s');
  const up = h('span', {class: 'badge'}, 'Uptime –');
  const names = {wifi: 'Wi-Fi', bluetooth: 'Bluetooth', airplane: 'Airplane mode', dark_mode: 'Dark mode', auto_rotate: 'Auto-rotate', stay_awake: 'Stay awake while charging', show_touches: 'Show touches'};
  const toggles = Object.keys(names).map(k => h('label', {}, names[k], h('input', {type: 'checkbox', class: 'switch', role: 'switch', checked: o.toggles[k], onchange: async ev => {
    const box = ev.currentTarget, on = box.checked;
    try {
      if (device.wireless && ((k === 'wifi' && !on) || (k === 'airplane' && on)) &&
        !await ask('This will cut your connection', 'The phone is connected over Wi-Fi, so the dashboard will lose it.', 'Turn off anyway', true)) throw new Error('cancelled');
      await post('toggle', {name: k, on});
      toast(`${names[k]} turned ${on ? 'on' : 'off'}`, 'good');
    } catch (e) { box.checked = !on; fail(e); }
  }})));
  const reboot = (mode, label) => act(async () => {
    if (!await ask(`${label}?`, mode ? 'The phone leaves Android and disconnects until you restart it from there.' : 'The phone disconnects while it restarts. If you use Wi-Fi debugging, you will need the cable to turn it on again.', label, true)) return;
    await post('reboot', {mode}); toast('Restarting the phone', 'good');
  });
  root.append(
    h('section', {class: 'card hero'}, h('div', {class: 'phone'}, icon('screen')), h('div', {class: 'grow'}, h('h2', {}, o.name),
      h('div', {class: 'row'}, h('span', {class: 'muted'}, [o.manufacturer, o.model].filter(Boolean).join(' ')), h('span', {class: 'badge'}, 'Android ' + o.android),
        h('span', {class: 'badge good'}, device.wireless ? 'Connected over Wi-Fi' : 'Connected over USB'), up)),
    btn('Take screenshot', () => save(url('/api/screen', {serial: S.serial, download: 1})), {ic: 'download'}),
    btn('Mirror screen', act(() => mirror({})), {ic: 'play', cls: 'primary'})),
    h('div', {class: 'tiles'}, battery.el, storage.el, memory.el, cpu.el),
    h('div', {class: 'cols'},
      h('section', {class: 'card'}, h('div', {class: 'card-head'}, h('h2', {}, 'CPU use'), h('span', {class: 'grow'}),
        btn('Export CSV', () => saveText('adb-recon-metrics.csv', 'time,cpu_percent,download_bytes_per_s,upload_bytes_per_s\n' + cpuChart.points().map((p, i) => {
          const n = netChart.points()[i]; return [new Date(p.t).toISOString(), p.v[0].toFixed(1), ...(n ? n.v.map(Math.round) : ['', ''])].join(',');
        }).join('\n') + '\n', 'text/csv'), {cls: 'ghost'})), cpuChart.el),
      h('section', {class: 'card'}, h('div', {class: 'card-head'}, h('h2', {}, 'Network'), h('span', {class: 'grow'}), h('div', {class: 'legend'}, h('span', {}, h('i', {class: 'key'}), 'Download'), h('span', {}, h('i', {class: 'key k2'}), 'Upload'))), netChart.el)),
    h('div', {class: 'cols wide-left'},
      h('section', {class: 'card'}, h('div', {class: 'card-head'}, h('h2', {}, 'Device details'), h('span', {class: 'grow'}), btn('Save report', () => saveText(`${o.model}-report.json`, JSON.stringify({name: o.name, ...Object.fromEntries(o.details), metrics: last}, null, 2), 'application/json'), {cls: 'ghost', ic: 'download'})), details(o.details)),
      h('div', {class: 'stack'}, h('section', {class: 'card'}, h('h2', {}, 'Quick settings'), h('div', {class: 'switches'}, toggles)),
        h('section', {class: 'card'}, h('h2', {}, 'Restart'), h('div', {class: 'row'}, btn('Restart', reboot('', 'Restart'), {ic: 'power'}), btn('Recovery', reboot('recovery', 'Restart to recovery')), btn('Bootloader', reboot('bootloader', 'Restart to bootloader')))))));
  let last = null, before = null;
  every(2000, async () => {
    const m = last = await get('metrics'), now = performance.now();
    if (m.battery) battery.set(m.battery.level, m.battery.level + '%', [m.battery.status, m.battery.temperature && m.battery.temperature.toFixed(1) + ' °C', 'health ' + m.battery.health.toLowerCase()].filter(Boolean).join(' · '), m.battery.level <= 10 ? 'bad' : m.battery.level <= 20 ? 'warn' : '');
    const used = (t, x) => { if (!x) return; const p = x.used / x.total * 100; t.set(p, Math.round(p) + '%', `${size(x.used)} of ${size(x.total)} used`, p >= 95 ? 'bad' : p >= 85 ? 'warn' : ''); };
    used(storage, m.storage); used(memory, m.memory);
    if (m.uptime) { const d = Math.floor(m.uptime / 86400), hr = Math.floor(m.uptime % 86400 / 3600); up.textContent = `Up ${d ? d + ' d ' : ''}${hr} h ${Math.floor(m.uptime % 3600 / 60)} min`; }
    if (before) {
      const secs = (now - before.now) / 1000;
      if (m.cpu && before.m.cpu && m.cpu.total > before.m.cpu.total) {
        const pct = Math.max(0, Math.min(100, 100 * (1 - (m.cpu.idle - before.m.cpu.idle) / (m.cpu.total - before.m.cpu.total))));
        cpu.set(pct, Math.round(pct) + '%', 'across all cores', pct >= 95 ? 'bad' : pct >= 85 ? 'warn' : ''); cpuChart.push(pct);
      }
      if (m.network && before.m.network) netChart.push(Math.max(0, m.network.rx - before.m.network.rx) / secs, Math.max(0, m.network.tx - before.m.network.tx) / secs);
    }
    before = {m, now};
  });
}

async function mirror(options) {
  toast('Starting the mirror window…');
  await post('mirror', {options});
  toast('Mirroring in a separate window', 'good');
}

// ---- screen ----------------------------------------------------------------------
function recordCard() {
  const quality = h('select', {}, [['standard', 'Standard'], ['high', 'High'], ['small', 'Small file']].map(([v, t]) => h('option', {value: v}, t)));
  const limit = h('select', {}, [['60', '1 minute'], ['30', '30 seconds'], ['180', '3 minutes']].map(([v, t]) => h('option', {value: v}, t)));
  const box = h('div'), list = h('div'), known = new Set();
  let first = true, was = null;
  const link = f => url('/api/generated', {id: f.id});
  const start = btn('Start recording', act(async () => { await post('record/start', {quality: quality.value, limit: Number(limit.value)}); await poll(); }), {ic: 'record', cls: 'primary'});
  const stop = btn('Stop and save', act(async () => { await post('record/stop', {}); await poll(); }), {cls: 'danger'});
  const time = h('span'), idle = h('div', {class: 'row top'}, field('Quality', quality), field('Stop after', limit), start), running = h('div', {class: 'row'}, h('span', {class: 'rec'}, h('i'), time), h('span', {class: 'grow'}), stop);
  async function poll() {
    const r = await get('record');
    if (was !== r.recording) { box.replaceChildren(r.recording ? running : idle); was = r.recording; }
    const mmss = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;
    if (r.recording) time.textContent = `Recording ${mmss(Math.min(r.elapsed, r.limit))} of ${mmss(r.limit)}`;
    const fresh = r.files.filter(f => !known.has(f.id));
    fresh.forEach(f => { known.add(f.id); if (!first) { save(link(f), f.name); toast('Recording saved to your downloads', 'good'); } });
    if (fresh.length || first) list.replaceChildren(...r.files.map(f => h('div', {class: 'row'}, h('span', {class: 'mono grow'}, f.name), h('span', {class: 'muted small'}, size(f.size)), iconBtn('Download ' + f.name, 'download', () => save(link(f), f.name)))));
    first = false;
  }
  every(1000, () => poll().catch(e => { if (was) fail(e); was = null; }));
  return h('section', {class: 'card'}, h('h2', {}, 'Record the screen'), h('p', {class: 'muted small'}, 'Saves an MP4 video, without sound. It keeps going if you open another page, and is removed from the phone once copied.'), h('br'), box, list);
}
async function screen(root) {
  const img = h('img', {alt: 'Phone screen', draggable: 'false'}), live = h('input', {type: 'checkbox', class: 'switch', role: 'switch'});
  let shown = '', busy = null, closed = false;
  const load = () => busy = busy || (async () => {
    try {
      const r = await fetch(url('/api/screen', {serial: S.serial}));
      if (!r.ok) throw new Error((await r.json()).error);
      const u = URL.createObjectURL(await r.blob());
      if (closed) return URL.revokeObjectURL(u);
      img.src = u; await img.decode().catch(() => {});
      if (shown) URL.revokeObjectURL(shown);
      shown = u;
    } finally { busy = null; }
  })();
  S.cleanup.push(() => { closed = true; if (shown) URL.revokeObjectURL(shown); });
  const input = body => post('input', body).then(() => new Promise(r => setTimeout(r, 350))).then(load);
  const at = e => { const b = img.getBoundingClientRect(); return [Math.round((e.clientX - b.left) / b.width * img.naturalWidth), Math.round((e.clientY - b.top) / b.height * img.naturalHeight)]; };
  let down = null;
  img.addEventListener('pointerdown', e => { if (e.button) return; e.preventDefault(); down = {p: at(e), t: Date.now()}; img.setPointerCapture(e.pointerId); });
  img.addEventListener('pointercancel', () => { down = null; });
  img.addEventListener('pointerup', e => {
    if (!down || !img.naturalWidth) return;
    const [x, y] = down.p, [x2, y2] = at(e), ms = Date.now() - down.t; down = null;
    const moved = Math.hypot(x2 - x, y2 - y) > img.naturalWidth * .03;
    // A swipe that goes nowhere is Android's long press.
    input(moved || ms > 500 ? {kind: 'swipe', x, y, x2: moved ? x2 : x, y2: moved ? y2 : y, ms} : {kind: 'tap', x, y}).catch(fail);
  });
  const key = (label, k, ic) => iconBtn(label, ic, act(() => input({kind: 'key', key: k})), '');
  const text = h('input', {placeholder: 'Type on the phone', 'aria-label': 'Text to type', maxLength: 500});
  const pick = (label, k, opts) => field(label, h('select', {'data-opt': k}, opts.map(([v, t]) => h('option', {value: v}, t))));
  const flag = (k, label) => h('label', {class: 'check'}, h('input', {type: 'checkbox', 'data-opt': k}), label);
  const form = h('section', {class: 'card'}, h('h2', {}, 'Mirror in a window'), h('p', {class: 'muted small'}, 'Opens scrcpy for smooth, full-speed control with sound.'), h('br'),
    h('div', {class: 'options'}, pick('Size', 'max_size', [['', 'Full'], ['1920', '1920 px'], ['1440', '1440 px'], ['1080', '1080 px'], ['720', '720 px']]),
      pick('Quality', 'bit_rate', [['', 'Default'], ['16', '16 Mbps'], ['8', '8 Mbps'], ['4', '4 Mbps'], ['2', '2 Mbps']]), pick('Frame rate', 'max_fps', [['', 'Default'], ['60', '60 fps'], ['30', '30 fps'], ['15', '15 fps']])),
    h('div', {class: 'checks'}, flag('no_audio', 'No sound'), flag('screen_off', 'Turn phone screen off'), flag('stay_awake', 'Keep phone awake'), flag('on_top', 'Always on top'), flag('fullscreen', 'Full screen'), flag('view_only', 'View only')),
    btn('Start mirroring', act(() => mirror(Object.fromEntries([...form.querySelectorAll('[data-opt]')].map(e => [e.dataset.opt, e.type === 'checkbox' ? e.checked : e.value])))), {cls: 'primary', ic: 'play'}));
  root.append(h('div', {class: 'screen-view'},
    h('div', {}, h('div', {class: 'phone-frame'}, img), h('div', {class: 'phone-keys'}, key('Back', 'back', 'back'), key('Home', 'home', 'home'), key('Recent apps', 'recents', 'recents'), key('Volume down', 'volume_down', 'volume_down'), key('Volume up', 'volume_up', 'volume_up'), key('Power', 'power', 'power'))),
    h('div', {class: 'stack'},
      h('section', {class: 'card'}, h('h2', {}, 'Control from here'), h('p', {class: 'muted'}, 'Click the picture to tap, drag to swipe, or hold to long-press.'), h('br'),
        h('div', {class: 'row'}, h('label', {class: 'check'}, live, 'Live view'), h('span', {class: 'grow'}), btn('Refresh', act(load), {ic: 'refresh'}), btn('Save image', () => save(url('/api/screen', {serial: S.serial, download: 1})), {ic: 'download'})), h('br'),
        h('form', {class: 'row', onsubmit: e => { e.preventDefault(); if (text.value) input({kind: 'text', text: text.value}).then(() => { text.value = ''; }).catch(fail); }}, h('div', {class: 'fill field'}, text), h('button', {class: 'btn'}, 'Type'), btn('Enter', act(() => input({kind: 'key', key: 'enter'}))), btn('Delete', act(() => input({kind: 'key', key: 'delete'}))))),
      recordCard(), form,
      h('section', {class: 'card'}, h('h2', {}, 'More keys'), h('div', {class: 'row'}, [['Notifications', 'notifications'], ['Wake', 'wake'], ['Sleep', 'sleep'], ['Play or pause', 'play_pause'], ['Previous track', 'previous'], ['Next track', 'next'], ['Mute', 'mute'], ['Camera', 'camera']].map(([l, k]) => btn(l, act(() => input({kind: 'key', key: k})))))))));
  await load();
  every(400, async () => { if (live.checked) await load(); });
}

// ---- files -------------------------------------------------------------------------
async function files(root) {
  let entries = [], order = ['name', 1], hidden = false;
  const crumbs = h('div', {class: 'crumbs'}), filter = h('input', {type: 'search', placeholder: 'Filter this folder', 'aria-label': 'Filter', oninput: () => draw()});
  const picker = h('input', {type: 'file', multiple: true, hidden: true, onchange: () => { upload([...picker.files]); picker.value = ''; }});
  const body = h('div', {class: 'scroll'}), card = h('section', {class: 'card flush'}, body), prog = h('progress', {max: 1, value: 0, hidden: true, 'aria-label': 'Upload progress'});
  async function open(path) {
    const mine = S.run, r = await get('ls', {path});
    if (mine !== S.run) return;
    S.path = r.path.replace(/(.)\/+$/, '$1'); entries = r.entries; filter.value = ''; draw();
  }
  const go = path => open(path).catch(fail);
  function view(e) {
    const path = join(S.path, e.name);
    if (e.is_dir) return go(path);
    if (isImage(e.name)) { const all = shown().filter(x => !x.is_dir && isImage(x.name)); return lightbox(all.map(x => join(S.path, x.name)), all.indexOf(e)); }
    if (isText(e.name)) return get('text', {path}).then(async t => {
      if (await dialog(e.name, [t.truncated && h('p', {class: 'muted'}, 'Showing the first 256 kB.'), h('pre', {}, t.text || '(empty file)')], [['Download', 'dl'], ['Close', '', 'primary']], 'large') === 'dl') save(fileUrl(path, true));
    }).catch(fail);
    save(fileUrl(path, true));
  }
  const shown = () => {
    const f = filter.value.toLowerCase(), [k, dir] = order;
    return entries.filter(e => (hidden || !e.name.startsWith('.')) && e.name.toLowerCase().includes(f))
      .sort((a, b) => (b.is_dir - a.is_dir) || dir * (k === 'name' ? a.name.localeCompare(b.name) : (a[k] || 0) - (b[k] || 0)));
  };
  function draw() {
    const parts = S.path.split('/').filter(Boolean);
    crumbs.replaceChildren(h('button', {type: 'button', onclick: () => go('/')}, 'Device'), ...parts.flatMap((p, i) => [h('span', {class: 'muted'}, '/'), h('button', {type: 'button', onclick: () => go('/' + parts.slice(0, i + 1).join('/'))}, p)]));
    const head = (label, k, cls) => h('th', {class: cls, 'aria-sort': order[0] === k ? (order[1] > 0 ? 'ascending' : 'descending') : 'none'}, h('button', {onclick: () => { order = [k, order[0] === k ? -order[1] : 1]; draw(); }}, label + (order[0] === k ? (order[1] > 0 ? ' ↑' : ' ↓') : '')));
    const rows = shown();
    if (!rows.length) return body.replaceChildren(empty(entries.length ? 'Nothing matches' : 'This folder is empty', entries.length ? 'Try another filter, or show hidden files.' : 'Drop files here to upload them.', 'files'));
    body.replaceChildren(h('table', {}, h('thead', {}, h('tr', {}, head('Name', 'name'), head('Size', 'size', 'num hide-s'), head('Modified', 'modified', 'hide-s'), h('th', {}, h('span', {class: 'sr'}, 'Actions')))),
      h('tbody', {}, rows.map(e => { const path = join(S.path, e.name); return h('tr', {}, h('td', {}, h('button', {class: 'name' + (e.is_dir ? ' dir' : ''), type: 'button', onclick: () => view(e)}, icon(e.is_dir ? 'files' : isImage(e.name) ? 'gallery' : 'file'), e.name)),
        h('td', {class: 'num muted hide-s'}, size(e.size)), h('td', {class: 'muted hide-s'}, when(e.modified)),
        h('td', {class: 'actions'}, !e.is_dir && iconBtn('Download ' + e.name, 'download', () => save(fileUrl(path, true))),
          iconBtn('Rename ' + e.name, 'edit', act(async () => { const n = await prompt_('Rename', 'New name', e.name); if (!n || n === e.name) return; if (n.includes('/')) throw new Error('A name cannot contain /'); await post('rename', {path, to: join(S.path, n)}); await open(S.path); })),
          iconBtn('Delete ' + e.name, 'trash', act(async () => { if (!await ask(`Delete ${e.name}?`, (e.is_dir ? 'The folder and everything in it' : 'This file') + ' will be removed from the phone. This cannot be undone.', 'Delete', true)) return; await post('delete', {path}); toast('Deleted ' + e.name, 'good'); await open(S.path); })))); }))));
  }
  async function upload(list) {
    const dir = S.path;
    try {
      const clash = list.filter(f => entries.some(e => e.name === f.name));
      if (clash.length && !await ask('Replace files?', clash.map(f => f.name).join('\n') + '\n\nalready on the phone.', 'Replace', true)) return;
      prog.hidden = false;
      for (const [i, f] of list.entries()) { await send('upload', {path: dir, name: f.name}, f, p => { prog.value = (i + p) / list.length; }); }
      toast(`Uploaded ${list.length} file${list.length > 1 ? 's' : ''} to ${dir}`, 'good');
      if (S.path === dir) await open(dir);
    } catch (e) { fail(e); } finally { prog.hidden = true; }
  }
  dropTarget(card, upload);
  root.append(h('div', {class: 'row'}, [['Internal storage', '/sdcard'], ['Camera', '/sdcard/DCIM'], ['Downloads', '/sdcard/Download'], ['Documents', '/sdcard/Documents'], ['Temporary', '/data/local/tmp']].map(([l, p]) => btn(l, () => go(p)))),
    h('div', {class: 'row'}, iconBtn('Up one folder', 'up', () => go(S.path.replace(/\/[^/]*$/, '') || '/'), ''), crumbs, filter, h('label', {class: 'check'}, h('input', {type: 'checkbox', onchange: e => { hidden = e.target.checked; draw(); }}), 'Hidden files'),
      btn('New folder', act(async () => { const n = await prompt_('New folder', 'Folder name', '', 'Create'); if (!n) return; if (n.includes('/')) throw new Error('A name cannot contain /'); await post('mkdir', {path: join(S.path, n)}); await open(S.path); }), {ic: 'plus'}), btn('Upload', () => picker.click(), {ic: 'upload', cls: 'primary'}), picker), prog, card);
  await open(S.path).catch(e => { if (S.path === '/sdcard') throw e; return open('/sdcard'); });
}
function dropTarget(el, onfiles) {
  const over = on => e => { e.preventDefault(); el.classList.toggle('drag', on); };
  el.addEventListener('dragover', over(true)); el.addEventListener('dragleave', over(false));
  el.addEventListener('drop', e => { over(false)(e); if (e.dataTransfer.files.length) onfiles([...e.dataTransfer.files]); });
}

// ---- gallery -----------------------------------------------------------------------
async function gallery(root) {
  root.append(h('p', {class: 'muted'}, 'Looking for photos…'));
  const mine = S.run, {images} = await get('gallery');
  if (mine !== S.run) return;
  const usable = images.filter(isImage).sort((a, b) => base(b).localeCompare(base(a)));
  const folders = [...new Set(usable.map(p => p.replace(/\/[^/]*$/, '')))].sort();
  const grid = h('div', {class: 'gallery'}), more = btn('Show more', () => draw(60)), count = h('span', {class: 'muted'});
  let list = usable, n = 0;
  function draw(add) {
    grid.append(...list.slice(n, n + add).map((p, i) => { const at = n + i; return h('button', {type: 'button', onclick: () => lightbox(list, at)}, h('img', {loading: 'lazy', src: fileUrl(p), alt: base(p)}), h('span', {}, base(p))); }));
    n = Math.min(list.length, n + add); more.hidden = n >= list.length; count.textContent = `Showing ${n} of ${list.length} photos`;
  }
  const reset = () => { const f = folder.value, q = filter.value.toLowerCase(); list = usable.filter(p => (!f || p.startsWith(f + '/')) && base(p).toLowerCase().includes(q)); n = 0; grid.replaceChildren(); draw(60); };
  const folder = h('select', {'aria-label': 'Folder', onchange: reset}, h('option', {value: ''}, 'All folders'), folders.map(f => h('option', {value: f}, f.replace('/sdcard/', ''))));
  const filter = h('input', {type: 'search', placeholder: 'Find by file name', 'aria-label': 'Filter', oninput: reset});
  root.replaceChildren(h('div', {class: 'row'}, folder, filter, h('span', {class: 'grow'}), count));
  if (!usable.length) return root.append(empty('No photos found', 'Looked in DCIM, Pictures, Download and Movies.', 'gallery'));
  root.append(grid, h('div', {class: 'row'}, more)); draw(60);
}

// ---- apps ----------------------------------------------------------------------------
async function apps(root) {
  let kind = 'user', packages = [], disabled = new Set();
  const body = h('div', {class: 'scroll'}), count = h('span', {class: 'muted'}), prog = h('progress', {max: 1, value: 0, hidden: true, 'aria-label': 'Install progress'});
  const filter = h('input', {type: 'search', placeholder: 'Find an app', 'aria-label': 'Find an app', oninput: () => draw()});
  const picker = h('input', {type: 'file', multiple: true, hidden: true, accept: '.apk,.xapk,.apks,.apkm', onchange: () => { install([...picker.files]); picker.value = ''; }});
  async function load() {
    const mine = S.run, want = kind, r = await get('apps', {system: want === 'user' ? 0 : 1});
    let list = r.packages;
    if (want === 'system') { const own = new Set((await get('apps', {system: 0})).packages); list = list.filter(p => !own.has(p)); }
    if (mine !== S.run || want !== kind) return;
    packages = list; disabled = new Set(r.disabled); draw();
  }
  function draw() {
    const f = filter.value.toLowerCase(), rows = packages.filter(p => p.toLowerCase().includes(f));
    count.textContent = `${rows.length} app${rows.length === 1 ? '' : 's'}`;
    body.replaceChildren(rows.length ? h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Package'), h('th', {}, 'State'), h('th', {}, h('span', {class: 'sr'}, 'Actions')))), h('tbody', {}, rows.map(p => h('tr', {},
      h('td', {}, h('button', {class: 'name', type: 'button', onclick: () => show(p).catch(fail)}, icon('apps'), p)), h('td', {}, h('span', {class: 'badge ' + (disabled.has(p) ? 'warn' : 'good')}, disabled.has(p) ? 'Disabled' : 'Enabled')),
      h('td', {class: 'actions'}, btn('Open', act(() => action(p, 'launch')), {cls: 'ghost'}), btn('Stop', act(() => action(p, 'stop')), {cls: 'ghost'}), btn('Details', act(() => show(p)), {cls: 'ghost'}), btn('Uninstall', act(() => remove(p)), {cls: 'ghost danger'})))))) : empty('No apps match', 'Try another search or list.', 'apps'));
  }
  const action = async (pkg, a) => { toast((await post('app/action', {package: pkg, action: a})).output, 'good'); };
  async function remove(pkg) {
    if (!await ask('Uninstall this app?', `${pkg}\n\nThe app and its data will be removed from the phone.`, 'Uninstall', true)) return;
    const r = await post('uninstall', {package: pkg});
    if (!r.ok) throw new Error(r.output || 'Uninstall failed');
    toast('Uninstalled ' + pkg, 'good'); await load();
  }
  async function show(pkg) {
    const a = await get('app', {package: pkg}), off = disabled.has(pkg);
    const choice = await dialog(pkg, [details(a.details), h('details', {}, h('summary', {}, `${a.permissions.length} granted permissions`), h('pre', {}, a.permissions.join('\n') || 'None'))],
      [['Uninstall', 'remove', 'danger'], ['Clear data', 'clear', 'danger'], [off ? 'Enable' : 'Disable', off ? 'enable' : 'disable'], ['Save APK', 'apk'], ['Open', 'launch', 'primary']], 'large');
    if (choice === 'remove') return remove(pkg);
    if (choice === 'apk') return save(url('/api/apk', {serial: S.serial, package: pkg}));
    if (!choice) return;
    if (choice === 'clear' && !await ask('Clear all data?', `${pkg} will lose its settings, accounts and files, as if newly installed.`, 'Clear data', true)) return;
    if (choice === 'disable' && !await ask('Disable this app?', `${pkg} will stop working until you enable it again. Disabling system apps can cause problems.`, 'Disable', true)) return;
    await action(pkg, choice);
    if (choice === 'enable' || choice === 'disable') await load();
  }
  async function install(list) {
    const good = list.filter(f => /\.(apk|xapk|apks|apkm)$/i.test(f.name));
    if (!good.length) return toast('Choose .apk, .xapk, .apks or .apkm files', 'bad');
    prog.hidden = false; prog.value = 0;
    try {
      let r;
      toast('Installing ' + (good.length === 1 ? good[0].name : good.length + ' split APKs') + '…');
      if (good.length === 1) r = await send('install', {name: good[0].name}, good[0], p => { prog.value = p; });
      else {
        const session = crypto.getRandomValues(new Uint32Array(4)).join('-');
        for (const [i, f] of good.entries()) await send('stage', {session, name: f.name}, f, p => { prog.value = (i + p) / good.length; });
        r = await post('install-staged', {session});
      }
      if (!r.ok) throw new Error(r.output || 'Install failed');
      toast('Installed', 'good'); await load();
    } catch (e) { fail(e); } finally { prog.hidden = true; }
  }
  const drop = h('div', {class: 'drop'}, 'Drop an APK, an app bundle, or all the split APKs of one app here  ', btn('Choose files', () => picker.click(), {ic: 'upload'}), picker);
  dropTarget(drop, install);
  root.append(drop, prog, h('div', {class: 'row'}, segmented([['user', 'Installed'], ['system', 'System'], ['all', 'All']], kind, k => { kind = k; load().catch(fail); }), filter, h('span', {class: 'grow'}), count), h('section', {class: 'card flush'}, body));
  await load();
}

// ---- processes ---------------------------------------------------------------------
async function processes(root) {
  let rows = [], by = 'memory';
  const body = h('div', {class: 'scroll'}), count = h('span', {class: 'muted'}), filter = h('input', {type: 'search', placeholder: 'Find a process', 'aria-label': 'Find a process', oninput: () => draw()});
  function draw() {
    const f = filter.value.toLowerCase(), list = rows.filter(p => (p.name + p.user + p.pid).toLowerCase().includes(f)).sort((a, b) => b[by] - a[by]);
    count.textContent = `${list.length} processes · updates every 5 seconds`;
    const top = Math.max(1, ...rows.map(p => p.memory));
    body.replaceChildren(h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Name'), h('th', {class: 'num'}, 'PID'), h('th', {class: 'hide-s'}, 'User'), h('th', {class: 'num'}, 'CPU'), h('th', {class: 'num'}, 'Memory'), h('th', {class: 'hide-s'}, h('span', {class: 'sr'}, 'Share of the largest')))),
      h('tbody', {}, list.slice(0, 200).map(p => h('tr', {}, h('td', {}, p.name), h('td', {class: 'num muted'}, String(p.pid)), h('td', {class: 'muted hide-s'}, p.user), h('td', {class: 'num'}, p.cpu.toFixed(1) + '%'), h('td', {class: 'num'}, size(p.memory)), h('td', {class: 'hide-s'}, h('div', {class: 'meter'}, h('i', {width_: p.memory / top * 100 + '%'}))))))));
  }
  root.append(h('div', {class: 'row'}, segmented([['memory', 'By memory'], ['cpu', 'By CPU']], by, k => { by = k; draw(); }), filter, h('span', {class: 'grow'}), count), h('section', {class: 'card flush'}, body));
  const load = async () => { rows = (await get('processes')).processes; draw(); };
  await load(); every(5000, load);
}

// ---- logs ------------------------------------------------------------------------------
async function logcat(root) {
  let rows = [], paused = false, crashes = false;
  const out = h('div', {class: 'console', tabIndex: 0, role: 'log', 'aria-live': 'off', 'aria-label': 'Device log'}), count = h('span', {class: 'muted'});
  const level = h('select', {'aria-label': 'Level', onchange: act(() => load())}, [['V', 'Verbose and up'], ['D', 'Debug and up'], ['I', 'Info and up'], ['W', 'Warnings and up'], ['E', 'Errors only']].map(([v, t]) => h('option', {value: v, selected: v === 'I'}, t)));
  const app = appPicker(act(() => load()));
  const isCrash = r => (r.tag === 'AndroidRuntime' && r.level === 'E') || (r.tag === 'DEBUG' && r.level === 'F') || /^ANR in /.test(r.message);
  const jump = btn('', () => { const all = out.querySelectorAll('.log.crash'); if (all.length) { if (!paused) pause.click(); all[all.length - 1].scrollIntoView({block: 'center'}); } }, {cls: 'danger'});
  jump.hidden = true;
  const filter = h('input', {type: 'search', placeholder: 'Filter by tag, text or PID', 'aria-label': 'Filter', class: 'fill', oninput: () => draw()});
  const shown = () => { const f = filter.value.toLowerCase(); return rows.filter(r => `${r.tag} ${r.message} ${r.pid}`.toLowerCase().includes(f)); };
  function draw() {
    const end = out.scrollHeight - out.scrollTop - out.clientHeight < 40, list = shown();
    out.replaceChildren(...(list.length ? list.map(r => h('div', {class: 'log' + (isCrash(r) ? ' crash' : '')}, h('time', {}, r.time), h('span', {class: 'lvl ' + r.level}, r.level), h('span', {class: 'muted'}, r.tag), h('span', {class: 'msg'}, r.message))) : [empty('No log lines', 'Nothing at this level matches yet.', 'logcat')]));
    count.textContent = `${list.length} lines`;
    const n = list.filter(r => /^FATAL EXCEPTION|^ANR in |^Fatal signal|^\*\*\* \*\*\*/.test(r.message)).length;
    jump.hidden = !n; jump.textContent = `${n} crash${n === 1 ? '' : 'es'}: show latest`;
    if (end) out.scrollTop = out.scrollHeight;
  }
  async function load() { const now = () => [level.value, app.value(), crashes].join(), asked = now(), r = await get('logcat', {level: level.value, lines: 600, package: app.value(), crashes: crashes ? 1 : 0}); if (asked === now()) { rows = r.entries; draw(); } }
  const pause = btn('Pause', () => { paused = !paused; pause.lastChild.textContent = paused ? 'Resume' : 'Pause'; pause.setAttribute('aria-pressed', String(paused)); }, {ic: 'pause'});
  root.append(h('div', {class: 'row'}, h('div', {class: 'fill field'}, app.input), app.options, app.current, segmented([[false, 'All logs'], [true, 'Crashes only']], crashes, v => { crashes = v; load().catch(fail); }), jump),
    h('div', {class: 'row'}, level, filter, count, pause, btn('Save', () => saveText('logcat.txt', shown().map(r => `${r.time} ${r.pid} ${r.level} ${r.tag}: ${r.message}`).join('\n') + '\n'), {ic: 'download'}),
    btn('Clear', act(async () => { if (!await ask("Clear the phone's log?", 'Everything logged so far will be erased.', 'Clear log', true)) return; await post('logcat/clear', {}); await load(); }), {ic: 'trash'})), h('section', {class: 'card flush'}, out));
  await load(); out.scrollTop = out.scrollHeight;
  every(2000, async () => { if (!paused) await load(); });
}

// ---- terminal -----------------------------------------------------------------------------
async function terminal(root) {
  const out = h('div', {class: 'console term', tabIndex: 0, role: 'log', 'aria-label': 'Terminal output'}), input = h('input', {'aria-label': 'Command', placeholder: 'Type a command, then press Enter', autocomplete: 'off', spellcheck: false});
  let at = S.history.length;
  const draw = () => { out.replaceChildren(...S.term.map(([cls, t]) => h('div', {class: cls}, t))); out.scrollTop = out.scrollHeight; };
  async function run(cmd) {
    if (!cmd.trim()) return;
    if (S.history[S.history.length - 1] !== cmd) S.history.push(cmd);
    at = S.history.length; input.value = ''; input.disabled = true; S.term.push(['cmd', '$ ' + cmd]); draw();
    try { const r = await post('shell', {command: cmd}); if (r.stdout) S.term.push(['', r.stdout.replace(/\n$/, '')]); if (r.stderr) S.term.push(['err', r.stderr.trim()]); if (r.code) S.term.push(['err', `exit code ${r.code}`]); } catch (e) { S.term.push(['err', e.message]); }
    S.term = S.term.slice(-400); input.disabled = false; draw(); input.focus();
  }
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') run(input.value);
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); at = Math.max(0, Math.min(S.history.length, at + (e.key === 'ArrowUp' ? -1 : 1))); input.value = S.history[at] || ''; }
  });
  root.append(h('div', {class: 'row'}, h('span', {class: 'muted'}, 'Try:'), ['uptime', 'df -h /sdcard', 'dumpsys battery', 'wm size'].map(c => btn(c, () => run(c), {cls: 'mono'})), h('span', {class: 'grow'}), btn('Clear', () => { S.term = []; draw(); }, {ic: 'trash'})),
    h('section', {class: 'card flush'}, out, h('div', {class: 'prompt'}, h('span', {class: 'mono muted'}, '$'), input)), h('p', {class: 'muted small'}, 'Each command runs on its own and stops after 60 seconds. Programs that wait for input will not work here.'));
  draw(); input.focus({preventScroll: true});
}

// ---- bug report ----------------------------------------------------------------------------
async function report(root) {
  const note = h('textarea', {placeholder: 'What did you do, what did you expect, and what happened instead?', maxLength: 20000}), app = appPicker(() => {});
  const flag = (label, hint) => { const box = h('input', {type: 'checkbox', checked: true}); return {box, el: h('label', {class: 'check'}, box, h('span', {}, label, ' ', h('span', {class: 'muted small'}, hint)))}; };
  const shot = flag('Screenshot', 'of the screen right now'), info = flag('Device details', 'model, Android version, storage; no serial number or phone name'), logs = flag('Logs and crashes', 'only from the app above, if you choose one');
  const out = h('section', {class: 'card', hidden: true});
  let last = null;
  const discard = async () => { if (last) { const id = last; last = null; await post('generated/discard', {id}); } out.hidden = true; };
  const create = btn('Create report', act(async () => {
    await discard();
    const r = await post('report', {note: note.value, package: app.value(), screenshot: shot.box.checked, details: info.box.checked, logs: logs.box.checked});
    last = r.id; out.hidden = false;
    out.replaceChildren(h('div', {class: 'card-head'}, h('h2', {}, 'Check it before you share it'), h('span', {class: 'grow'}), btn('Discard', act(discard)), btn(`Save zip (${size(r.size)})`, () => save(url('/api/generated', {id: r.id}), r.name), {ic: 'download', cls: 'primary'})),
      h('p', {class: 'muted'}, 'Screenshots and logs can contain names, messages or account details. Open each file and make sure you are happy to share it.'), h('br'),
      ...r.files.map(f => h('details', {class: 'report-file', open: !!f.image}, h('summary', {}, icon(f.image ? 'gallery' : 'file'), h('strong', {class: 'grow'}, f.name), h('span', {class: 'muted small'}, size(f.size))), f.image ? h('img', {src: url('/api/generated', {id: f.image}), alt: 'Screenshot in this report'}) : h('pre', {tabIndex: 0}, f.text))));
    out.scrollIntoView({block: 'start'});
  }), {ic: 'report', cls: 'primary'});
  root.append(h('section', {class: 'card'}, h('h2', {}, 'Report a problem'), h('p', {class: 'muted'}, 'Collects what a developer needs into one zip file. Nothing is sent anywhere.'), h('br'),
    h('div', {class: 'stack'}, field('What went wrong', note), h('div', {class: 'row top'}, field('App (optional)', app.input, 'fill'), app.options, app.current), shot.el, info.el, logs.el, h('div', {}, create))), out);
}

// ---- connections -----------------------------------------------------------------------------
async function devices(root) {
  const host = h('input', {placeholder: '192.168.1.24:5555 or a saved name'}), saveAs = h('input', {placeholder: 'Optional'}), savedBox = h('div'), found = h('div'), table = h('div', {class: 'scroll'});
  const subnet = h('input', {placeholder: 'Automatic, or 192.168.1.0/24'});
  const connect = async target => { const r = await guarded('connect', {host: target}); toast(r.output, r.ok ? 'good' : 'bad'); await refreshDevices(); draw(); return r.ok; };
  function draw() {
    table.replaceChildren(S.devices.length ? h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Device'), h('th', {}, 'Serial or address'), h('th', {class: 'hide-s'}, 'Android'), h('th', {}, 'Link'), h('th', {}, 'State'), h('th', {}, h('span', {class: 'sr'}, 'Actions')))), h('tbody', {}, S.devices.map(d => h('tr', {},
      h('td', {}, h('strong', {}, d.model || 'Unknown')), h('td', {class: 'mono'}, d.serial), h('td', {class: 'hide-s'}, d.android), h('td', {}, d.wireless ? 'Wi-Fi' : 'USB'), h('td', {}, h('span', {class: 'badge ' + (d.state === 'device' ? 'good' : 'bad')}, d.state === 'device' ? 'Ready' : d.state === 'unauthorized' ? 'Waiting for approval' : d.state)),
      h('td', {class: 'actions'}, d.state === 'device' && !d.wireless && btn('Switch to Wi-Fi', act(async () => {
        if (!await ask('Turn on Wi-Fi debugging?', 'This opens port 5555 on the phone until it restarts or you switch back to USB. Only do this on a network you trust.', 'Turn on')) return;
        toast('Switching to Wi-Fi…'); const r = await guarded('tcpip', {serial: d.serial}); toast(r.ok ? r.connected : 'Could not switch to Wi-Fi', r.ok && /^(already )?connected/.test(r.connected) ? 'good' : 'bad'); await refreshDevices(); draw();
      })), d.state === 'device' && btn('USB only', act(async () => { if (!await ask('Turn off Wi-Fi debugging?', 'The phone closes its network port. Wireless connections to it will drop.', 'Turn off')) return; await post('usb', {serial: d.serial}); toast('The phone is back to USB only', 'good'); setTimeout(() => refreshDevices().then(draw, fail), 2500); })),
        d.wireless && btn('Disconnect', act(async () => { await post('disconnect', {serial: d.serial}); await refreshDevices(); draw(); }), {cls: 'danger'})))))) : empty('No devices yet', 'Plug in a phone with USB debugging on, then tap Allow on its screen.', 'devices'));
  }
  async function saved() {
    const list = (await get('saved')).saved;
    savedBox.replaceChildren(list.length ? h('table', {}, h('tbody', {}, list.map(d => h('tr', {}, h('td', {}, h('strong', {}, d.name)), h('td', {class: 'mono'}, d.target), h('td', {class: 'actions'}, btn('Connect', act(() => connect(d.name))), iconBtn('Forget ' + d.name, 'trash', act(async () => { if (!await ask(`Forget ${d.name}?`, 'You can add it again later.', 'Forget', true)) return; await post('saved/remove', {name: d.name}); await saved(); }))))))) : h('p', {class: 'muted'}, 'Name an address when you connect and it will be kept here.'));
  }
  const onSubmit = fn => e => { e.preventDefault(); act(fn)({currentTarget: e.submitter}); };
  // Wireless debugging shows two different ports: a pairing port in the pop-up, and a
  // separate connection port on the main screen. Pair with the first, connect with the second.
  function pairCard() {
    const addr = h('input', {placeholder: '192.168.1.24:37123', autocomplete: 'off'});
    const code = h('input', {placeholder: '000000', inputMode: 'numeric', maxLength: 6, autocomplete: 'off'});
    const port = h('input', {placeholder: 'e.g. 42133', inputMode: 'numeric', autocomplete: 'off'});
    const name = h('input', {placeholder: 'Optional'});
    const body = h('div');
    let ip = '';
    const steps = h('ol', {class: 'steps'},
      h('li', {}, 'On the phone, open ', h('strong', {}, 'Settings \u2192 Developer options \u2192 Wireless debugging'), ' and turn it on.'),
      h('li', {}, 'Tap ', h('strong', {}, 'Pair device with pairing code'), '.'),
      h('li', {}, 'Enter the IP address, port and 6-digit code it shows, below.'));
    const stepPair = () => h('form', {class: 'row top', onsubmit: onSubmit(async () => {
      const target = addr.value.trim();
      await guarded('pair', {host: target, code: code.value.trim()});
      ip = target.replace(/:\d+$/, '');
      code.value = '';
      toast('Paired. Now add the connection port.', 'good');
      body.replaceChildren(stepConnect());
      port.focus();
    })}, field('IP address & port', addr, 'fill'), field('Code', code), h('button', {class: 'btn primary'}, 'Pair'));
    const stepConnect = () => h('div', {class: 'stack'},
      h('div', {}, h('span', {class: 'badge good'}, '\u2713 Paired with ' + ip)),
      h('p', {class: 'muted small'}, 'Back on the main Wireless debugging screen, read the ', h('strong', {}, 'IP address & Port'), ' shown there \u2014 that port is not the pairing port \u2014 and enter the port here.'),
      h('form', {class: 'row top', onsubmit: onSubmit(async () => {
        const p = port.value.trim();
        if (!/^\d+$/.test(p)) throw new Error('Enter the port number from the Wireless debugging screen');
        const target = ip + ':' + p, as = name.value.trim();
        if (await connect(target) && as) { await post('saved/add', {name: as, target}); name.value = ''; await saved(); }
      })}, field('Connection port', port), field('Save as', name), h('button', {class: 'btn primary'}, 'Connect')),
      h('div', {}, btn('Pair a different device', () => { addr.value = ''; body.replaceChildren(stepPair()); }, {cls: 'ghost'})));
    body.append(stepPair());
    return h('section', {class: 'card'}, h('h2', {}, 'Pair over Wi-Fi'),
      h('p', {class: 'muted small'}, 'No cable needed, on Android 11 and later. You pair once; the phone then remembers this computer.'),
      steps, body);
  }
  root.append(h('section', {class: 'card flush'}, table), h('div', {class: 'cols'},
    h('section', {class: 'card'}, h('h2', {}, 'Connect over the network'), h('form', {class: 'row top', onsubmit: onSubmit(async () => {
      const target = host.value.trim(), name = saveAs.value.trim();
      if (!target) throw new Error('Enter an address first');
      if (await connect(target) && name) { await post('saved/add', {name, target}); saveAs.value = ''; await saved(); }
    })}, field('Address', host, 'fill'), field('Save as', saveAs), h('button', {class: 'btn primary'}, 'Connect'))),
    h('section', {class: 'card'}, h('h2', {}, 'Saved devices'), savedBox),
    pairCard(),
    h('section', {class: 'card'}, h('h2', {}, 'Find devices on this network'), h('p', {class: 'muted small'}, 'Looks for open adb ports. Nothing is connected until you choose it.'), h('br'), h('form', {class: 'row top', onsubmit: onSubmit(async () => {
      found.replaceChildren(h('p', {class: 'muted'}, 'Scanning…'));
      try { const {hosts} = await post('scan', {subnet: subnet.value.trim()}); found.replaceChildren(hosts.length ? h('table', {}, h('tbody', {}, hosts.map(x => h('tr', {}, h('td', {class: 'mono'}, x), h('td', {class: 'actions'}, btn('Connect', act(async () => { if (await ask(`Connect to ${x}?`, 'Only connect to devices you own or are allowed to test.', 'Connect')) await connect(x); }))))))) : h('p', {class: 'muted'}, 'No devices with an open adb port were found.')); } catch (e) { found.replaceChildren(); throw e; }
    })}, field('Network', subnet, 'fill'), h('button', {class: 'btn'}, 'Scan')), found)));
  draw(); await saved();
}

// ---- frame -------------------------------------------------------------------------------------
const VIEWS = {overview, screen, files, gallery, apps, processes, logcat, terminal, report, devices};
async function show() {
  const name = location.hash.slice(1), view = VIEWS[name] ? name : 'overview', main = $('#main');
  if (name === 'main') return;
  S.cleanup.splice(0).forEach(f => f()); S.view = view;
  const mine = ++S.run, root = h('div', {class: 'view'});
  $('#title').textContent = TITLES[view]; document.title = `${TITLES[view]} · adb-recon`; $('#sidebar').classList.remove('open');
  document.querySelectorAll('nav a').forEach(a => a.dataset.view === view ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  main.replaceChildren(root); main.scrollTop = 0;
  if (!S.serial && view !== 'devices') return root.append(h('section', {class: 'card'}, empty('No phone connected', 'Turn on USB debugging, plug the phone in, and tap Allow on its screen. This page updates by itself.', 'screen', h('a', {class: 'btn primary', href: '#devices'}, 'Connect over the network'))));
  try { await VIEWS[view](root); } catch (e) {
    if (mine === S.run) root.replaceChildren(h('section', {class: 'card'}, empty('This page could not load', e.message, 'refresh', btn('Try again', show))));
  }
}
async function refreshDevices() {
  const {devices} = await get('devices'), ready = devices.filter(d => d.state === 'device'), sel = $('#device');
  S.devices = devices;
  sel.replaceChildren(...(ready.length ? ready.map(d => h('option', {value: d.serial}, `${d.model || d.serial} · ${d.wireless ? 'Wi-Fi' : 'USB'}`)) : [h('option', {value: ''}, devices.length ? 'Waiting for approval' : 'No device')]));
  const old = S.serial;
  S.serial = ready.some(d => d.serial === old) ? old : ready.length ? ready[0].serial : '';
  sel.value = S.serial; $('#device-dot').classList.toggle('on', !!S.serial);
  return S.serial !== old;
}
function palette() {
  const items = [...Object.entries(TITLES).map(([v, t]) => [t, v, () => { location.hash = v; }]), ['Mirror screen', 'play', act(() => mirror({}))], ['Take screenshot', 'download', () => save(url('/api/screen', {serial: S.serial, download: 1}))], ['Switch theme', 'theme', theme], ['Refresh', 'refresh', () => $('#refresh').click()]];
  let at = 0, list = items;
  const input = h('input', {placeholder: 'Go to a page or run an action', 'aria-label': 'Search'}), ul = h('ul', {role: 'listbox'}), d = h('dialog', {class: 'palette', 'aria-label': 'Search'}, input, ul);
  const pick = i => { d.close(); if (list[i]) list[i][2](); };
  const draw = () => ul.replaceChildren(...list.map(([t, ic], i) => h('li', {role: 'option', 'aria-selected': String(i === at), onclick: () => pick(i)}, icon(ic), t)));
  input.addEventListener('input', () => { list = items.filter(x => x[0].toLowerCase().includes(input.value.toLowerCase())); at = 0; draw(); });
  input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); pick(at); } if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); at = (at + (e.key === 'ArrowDown' ? 1 : -1) + list.length) % (list.length || 1); draw(); } });
  d.addEventListener('click', e => { if (e.target === d) d.close(); }); d.addEventListener('close', () => d.remove());
  document.body.append(d); draw(); d.showModal(); input.focus();
}
function theme() {
  const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = t; localStorage.setItem('adb-recon-theme', t);
}
async function start() {
  const asked = new URLSearchParams(location.search).get('theme');
  document.documentElement.dataset.theme = ['light', 'dark'].includes(asked) ? asked : localStorage.getItem('adb-recon-theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  $('#theme').onclick = theme; $('#palette-open').onclick = palette; $('#menu').onclick = () => $('#sidebar').classList.toggle('open');
  $('#main').addEventListener('click', () => $('#sidebar').classList.remove('open'));
  $('#device').onchange = e => { S.serial = e.target.value; S.path = '/sdcard'; S.term = []; show(); };
  $('#refresh').onclick = act(async () => { await refreshDevices(); await show(); });
  addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); if (!$('dialog[open]')) palette(); } });
  addEventListener('hashchange', show);
  try { S.status = await get('status'); $('#version').textContent = 'Version ' + S.status.version; $('#demo').hidden = !S.status.demo; await refreshDevices(); } catch (e) { fail(e); }
  await show();
  // Notice phones being plugged in or removed.
  setInterval(async () => {
    if (document.hidden) return;
    try { const before = JSON.stringify(S.devices); const changed = await refreshDevices(); if (changed || (S.view === 'devices' && before !== JSON.stringify(S.devices) && !$('dialog[open]'))) show(); } catch (e) { /* server stopped; actions will say so */ }
  }, 5000);
}
start();
