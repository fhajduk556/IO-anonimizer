// Wspólne narzędzia interfejsu: tłumaczenia, API, budowanie DOM, komunikaty, dialogi.

let dict = {};
export const state = { user: null };

export async function loadI18n() {
  const r = await fetch('/static/i18n/pl.json', { cache: 'no-store' });
  dict = await r.json();
}

export function t(key, vars = {}) {
  let s = dict[key] ?? key;
  for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, v);
  return s;
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === 'string' ? detail : (detail?.message || t('app.error')));
    this.status = status;
    this.detail = detail;
  }
}

export async function api(method, url, body, opts = {}) {
  const headers = { 'X-Requested-With': 'anonimizator' };
  // automatyczne odświeżanie nie jest aktywnością użytkownika (WF-06)
  if (opts.background) headers['X-Background'] = '1';
  let payload = body;
  if (body !== undefined && !(body instanceof FormData) && !(body instanceof Blob) && !(body instanceof ArrayBuffer)) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  if (body instanceof Blob || body instanceof ArrayBuffer) headers['Content-Type'] = 'application/octet-stream';
  const r = await fetch(url, { method, headers, body: payload, credentials: 'same-origin', signal: opts.signal });
  if (r.status === 401 && !url.startsWith('/api/auth/')) {
    state.user = null;
    toast(t('app.session_expired'), true);
    location.hash = '#/logowanie';
    throw new ApiError(401, t('app.session_expired'));
  }
  const ct = r.headers.get('content-type') || '';
  const data = ct.includes('application/json') ? await r.json() : await r.text();
  if (!r.ok) throw new ApiError(r.status, data?.detail ?? data);
  return data;
}

// h('div', {class: 'x', onclick: fn}, 'tekst', child)
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k === 'html') el.innerHTML = v;
    else if (k in el && typeof v !== 'string') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

let uid = 0;
export const nid = (p = 'f') => `${p}-${++uid}`;

export function field(label, input, help) {
  const id = input.id || nid();
  input.id = id;
  const helpEl = help ? h('div', { class: 'muted small', id: `${id}-help` }, help) : null;
  if (helpEl) input.setAttribute('aria-describedby', helpEl.id);
  return h('div', {}, h('label', { for: id }, label), input, helpEl);
}

export function checkbox(label, checked, onchange, attrs = {}) {
  const input = h('input', { type: 'checkbox', checked, onchange, ...attrs });
  return { el: h('label', { class: 'check' }, input, h('span', {}, label)), input };
}

export function announce(msg) {
  const a = document.getElementById('announcer');
  a.textContent = '';
  setTimeout(() => { a.textContent = msg; }, 30);
}

export function toast(msg, err = false) {
  const box = document.getElementById('toasts');
  const el = h('div', { class: `toast${err ? ' err' : ''}` }, msg);
  box.append(el);
  setTimeout(() => el.remove(), err ? 8000 : 4500);
}

export function showError(e) {
  let msg = e?.message || t('app.error');
  if (e?.detail?.errors && Array.isArray(e.detail.errors) && typeof e.detail.errors[0] === 'string') {
    msg += ' ' + e.detail.errors.join(' ');
  }
  toast(msg, true);
}

// Dialog modalny z zarządzaniem fokusem (WCAG 2.4.3)
export function dialog(title, content, buttons) {
  const dlg = document.getElementById('dialog');
  const prev = document.activeElement;
  return new Promise((resolve) => {
    dlg.replaceChildren(
      h('h2', { id: 'dialog-title' }, title),
      typeof content === 'string' ? h('p', {}, content) : content,
      h('div', { class: 'actions' }, buttons.map((b) => h('button', {
        class: b.class || '', type: 'button',
        onclick: () => { const v = b.value?.(); if (v === false) return; resolve(v ?? b.result); dlg.close(); },
      }, b.label))),
    );
    dlg.onclose = () => { prev?.focus?.(); resolve(undefined); };
    dlg.showModal();
    const first = dlg.querySelector('input, select, textarea, button');
    first?.focus();
  });
}

export function confirmDialog(message, okLabel = t('app.confirm'), danger = false) {
  return dialog(t('app.confirm'), message, [
    { label: t('app.cancel'), class: 'secondary', result: false },
    { label: okLabel, class: danger ? 'danger' : '', result: true },
  ]).then((v) => v === true);
}

export function promptDialog(title, label, type = 'text') {
  const input = h('input', { type, autocomplete: 'one-time-code', inputmode: type === 'text' ? 'numeric' : undefined });
  const wrap = field(label, input);
  return dialog(title, wrap, [
    { label: t('app.cancel'), class: 'secondary', result: null },
    { label: t('app.confirm'), value: () => input.value },
  ]);
}

export function fmtTime(s) {
  if (s === null || s === undefined || isNaN(s)) return '–';
  s = Math.max(0, s);
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = Math.floor(s % 60);
  return hh ? `${hh}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${mm}:${String(ss).padStart(2, '0')}`;
}

export function fmtTc(s, fps = 25) {
  const f = Math.floor((s % 1) * fps);
  return `${fmtTime(s)}.${String(f).padStart(2, '0')}`;
}

export function fmtDate(ts) {
  if (!ts) return '–';
  return new Date(ts * 1000).toLocaleString('pl-PL');
}

export function fmtBytes(b) {
  if (!b) return '0 B';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.min(Math.floor(Math.log(b) / Math.log(1024)), u.length - 1);
  return `${(b / 1024 ** i).toFixed(i ? 1 : 0)} ${u[i]}`;
}

export function fmtDuration(s) {
  if (s < 60) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400) return `${(s / 3600).toFixed(s % 3600 ? 1 : 0)} h`;
  return `${(s / 86400).toFixed(s % 86400 ? 1 : 0)} dni`;
}

export function statusBadge(status) {
  const cls = { gotowe: 'ok', 'do przeglądu': 'warn', błąd: 'err', odrzucony: 'err', wygasłe: 'err' }[status] || 'info';
  return h('span', { class: `badge ${cls}` }, t(`status.${status}`));
}

export function setTitle(title) {
  document.title = `${title} – ${t('app.title')}`;
}

// replaceChildren zamienia null na tekst „null” – pomijamy puste elementy tak jak h()
export function fill(el, ...children) {
  el.replaceChildren(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

export function page(title, ...children) {
  setTitle(title);
  const main = document.getElementById('main');
  fill(main, h('h1', {}, title), ...children);
  main.focus();
  return main;
}

export function tabs(defs, initial = 0) {
  const list = h('div', { class: 'tabs', role: 'tablist' });
  const panels = [];
  const buttons = defs.map((d, i) => {
    const id = nid('tab');
    const panel = h('div', { class: 'tabpanel', role: 'tabpanel', id: `${id}-p`, 'aria-labelledby': id, hidden: i !== initial });
    panels.push(panel);
    const b = h('button', {
      role: 'tab', id, type: 'button', 'aria-controls': panel.id, 'aria-selected': String(i === initial), tabindex: i === initial ? '0' : '-1',
      onclick: () => select(i),
      onkeydown: (e) => {
        if (e.key === 'ArrowRight') { select((i + 1) % defs.length); buttons[(i + 1) % defs.length].focus(); }
        if (e.key === 'ArrowLeft') { const j = (i - 1 + defs.length) % defs.length; select(j); buttons[j].focus(); }
      },
    }, d.label);
    return b;
  });
  function select(i) {
    buttons.forEach((b, j) => { b.setAttribute('aria-selected', String(i === j)); b.tabIndex = i === j ? 0 : -1; });
    panels.forEach((p, j) => { p.hidden = i !== j; });
    defs[i].onshow?.(panels[i]);
  }
  list.append(...buttons);
  defs.forEach((d, i) => d.render?.(panels[i]));
  return { el: h('div', {}, list, ...panels), panels, select };
}

export function download(url) {
  const a = h('a', { href: url, download: '' });
  document.body.append(a);
  a.click();
  a.remove();
}
