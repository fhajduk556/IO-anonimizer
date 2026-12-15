import { api, checkbox, confirmDialog, download, field, fmtDate, fmtTime, h, page, showError, t, toast, announce } from '../core.js';

export async function liveView() {
  const box = h('div', {});
  page(t('live.title'), box);
  let timer = null;
  let imgTimer = null;
  let reporters = [];
  try { reporters = await api('GET', '/api/reporters'); } catch { /* lista opcjonalna */ }

  async function show() {
    clearInterval(timer); clearInterval(imgTimer);
    let st;
    try { st = await api('GET', '/api/live/status'); } catch (e) { showError(e); return; }
    if (st.active) console_(st); else form(st);
  }

  // ---------------------------------------------------------------- formularz startu (WF-40)
  async function form(st) {
    const cfg = { face: true, txt: { plates: true, other: true }, voice: { mute_pii: true, modify: true } };
    const url = h('input', { type: 'text', placeholder: 'rtsp://kamera.lokalna:554/stream', required: true, autocomplete: 'off' });
    const user = h('input', { type: 'text', autocomplete: 'off' });
    const pass = h('input', { type: 'password', autocomplete: 'new-password' });
    const mk = (label, get, set) => checkbox(label, get(), (e) => set(e.target.checked));
    const face = mk(t('new.face'), () => cfg.face, (v) => { cfg.face = v; });
    const plates = mk(t('new.txt_plates'), () => cfg.txt.plates, (v) => { cfg.txt.plates = v; });
    const other = mk(t('new.txt_other'), () => cfg.txt.other, (v) => { cfg.txt.other = v; });
    const mute = mk(t('new.voice_mute'), () => cfg.voice.mute_pii, (v) => { cfg.voice.mute_pii = v; });
    const mod = mk(t('new.voice_modify'), () => cfg.voice.modify, (v) => { cfg.voice.modify = v; });
    const record = checkbox(t('live.record'), true, () => {});
    const rep = h('select', {}, h('option', { value: '' }, t('new.reporter_none')), reporters.map((r) => h('option', { value: r.id }, r.name)));
    let history = [];
    try { history = await api('GET', '/api/live/history'); } catch { /* brak historii */ }
    box.replaceChildren(
      st.busy ? h('p', { class: 'alert warn' }, t('live.busy')) : '',
      h('form', {
        class: 'panel',
        onsubmit: async (e) => {
          e.preventDefault();
          try {
            await api('POST', '/api/live/start', { url: url.value, username: user.value, password: pass.value, config: cfg, reporter_id: rep.value || null, record: record.input.checked });
            toast(t('live.started'));
            setTimeout(show, 800);
          } catch (err) { showError(err); }
        },
      },
      field(t('live.url'), url), h('div', { class: 'row' }, h('div', { class: 'grow' }, field(t('live.user'), user)), h('div', { class: 'grow' }, field(t('live.pass'), pass))),
      h('fieldset', {}, h('legend', {}, 'FACE'), face.el),
      h('fieldset', {}, h('legend', {}, 'TXT'), plates.el, other.el),
      h('fieldset', {}, h('legend', {}, 'VOICE'), mute.el, mod.el),
      field(t('new.reporter'), rep), record.el,
      h('div', { class: 'actions' }, h('button', { type: 'submit', class: 'big', disabled: st.busy }, t('live.start')))),
      history.length ? h('section', { class: 'panel' }, h('h2', {}, t('live.history')),
        h('table', {}, h('thead', {}, h('tr', {}, ['Start', 'Koniec', 'p95', 'Fail-closed', t('jobs.expires'), ''].map((x) => h('th', { scope: 'col' }, x)))),
          h('tbody', {}, history.map((s) => h('tr', {},
            h('td', {}, fmtDate(s.started_at)), h('td', {}, fmtDate(s.ended_at)),
            h('td', { class: 'num' }, s.p95_ms ? `${(s.p95_ms / 1000).toFixed(1)} s` : '–'),
            h('td', { class: 'num' }, s.fail_closed_events), h('td', {}, fmtDate(s.expires_at)),
            h('td', {}, s.recording ? h('button', { type: 'button', class: 'secondary', onclick: () => download(`/api/live/recording/${s.recording}`) }, t('live.recording')) : '')))))) : '');
    url.focus();
  }

  // ---------------------------------------------------------------- konsola (WF-42..WF-46)
  function console_(st) {
    const img = h('img', { alt: t('live.preview'), width: 640, height: 360 });
    const canvas = h('canvas', { 'aria-hidden': 'true' });
    const wrap = h('div', { class: 'preview-wrap' }, img, canvas);
    const banner = h('div', { class: 'state-banner ok', role: 'status', 'aria-live': 'assertive' });
    const metrics = h('dl', { class: 'metrics' });
    const alarms = h('ul', { class: 'list', 'aria-live': 'polite' });
    const masks = h('ul', { class: 'list' });
    let blackout = st.blackout;
    const blackBtn = h('button', {
      type: 'button', class: 'danger big',
      onclick: async () => {
        try { const r = await api('POST', '/api/live/blackout', { on: !blackout }); blackout = r.blackout; refresh(); } catch (e) { showError(e); }
      },
    });
    const repBtn = h('button', {
      type: 'button', class: 'big',
      onclick: async () => { try { await api('POST', '/api/live/reporter-voice'); toast(t('live.reporter_voice')); } catch (e) { showError(e); } },
    }, t('live.reporter_voice'));
    const stopBtn = h('button', {
      type: 'button', class: 'secondary',
      onclick: async () => { if (await confirmDialog(t('live.stop_confirm'), t('live.stop'), true)) { await api('POST', '/api/live/stop').catch(showError); setTimeout(show, 1500); } },
    }, t('live.stop'));

    box.replaceChildren(h('div', { class: 'live-grid' },
      h('section', { 'aria-label': t('live.preview') }, wrap, h('p', { class: 'small muted' }, t('live.manual_mask')), h('h2', {}, t('live.masks')), masks),
      h('section', { class: 'side' }, banner, blackBtn, repBtn, h('p', { class: 'small muted' }, t('live.reporter_help')),
        h('div', { class: 'panel' }, metrics),
        h('div', { class: 'panel' }, h('h2', {}, t('live.alarms')), alarms), stopBtn)));
    blackBtn.focus();

    // rysowanie maski ręcznej na podglądzie
    let drag = null;
    const ctx = canvas.getContext('2d');
    const rel = (e) => { const r = canvas.getBoundingClientRect(); return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]; };
    canvas.addEventListener('pointerdown', (e) => { const [x, y] = rel(e); drag = { x0: x, y0: y, x1: x, y1: y }; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener('pointermove', (e) => {
      if (!drag) return;
      [drag.x1, drag.y1] = rel(e);
      canvas.width = canvas.clientWidth; canvas.height = canvas.clientHeight;
      ctx.strokeStyle = '#ff9e1b'; ctx.lineWidth = 3;
      ctx.strokeRect(drag.x0 * canvas.width, drag.y0 * canvas.height, (drag.x1 - drag.x0) * canvas.width, (drag.y1 - drag.y0) * canvas.height);
    });
    canvas.addEventListener('pointerup', async () => {
      if (!drag) return;
      const d = drag; drag = null;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      const x = Math.min(d.x0, d.x1), y = Math.min(d.y0, d.y1), w = Math.abs(d.x1 - d.x0), hh = Math.abs(d.y1 - d.y0);
      if (w < 0.01 || hh < 0.01) return;
      try { await api('POST', '/api/live/masks', { x, y, w, h: hh }); refresh(); } catch (e) { showError(e); }
    });

    let lastAlarm = 0;
    async function refresh() {
      let s;
      try { s = await api('GET', '/api/live/status'); } catch { return; }
      if (!s.active) { clearInterval(timer); clearInterval(imgTimer); toast(s.error || 'Sesja zakończona.'); show(); return; }
      blackout = s.blackout;
      blackBtn.textContent = blackout ? t('live.unblackout') : t('live.blackout');
      blackBtn.setAttribute('aria-pressed', String(blackout));
      banner.className = `state-banner ${s.blackout || s.fail_closed ? 'err' : 'ok'}`;
      banner.textContent = s.blackout ? t('live.blackout_on') : s.fail_closed ? t('live.fail_closed') : t('live.ok');
      const rows = [
        [t('live.output'), s.output_url],
        [t('live.latency'), s.latency_ms !== null ? `${(s.latency_ms / 1000).toFixed(1)} s (p95 ${s.latency_p95_ms ? (s.latency_p95_ms / 1000).toFixed(1) : '–'} s, limit 15 s)` : '–'],
        [t('live.fps'), `${s.fps_in} / ${s.fps_analysis} / ${s.fps_out}`],
        [t('live.gpu'), s.gpu?.util !== null && s.gpu?.util !== undefined ? `${s.gpu.util}% (${s.gpu.mem_used_mb}/${s.gpu.mem_total_mb} MB)` : '–'],
        [t('live.masks'), s.active_masks],
        [t('stats.words_muted'), s.words_muted],
        ['Fail-closed', s.fail_closed_events],
        [t('live.remaining'), fmtTime(s.remaining_s)],
      ];
      metrics.replaceChildren(...rows.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, String(v))]));
      alarms.replaceChildren(...(s.alarms.length ? s.alarms.slice().reverse().map((a) => h('li', {}, `${new Date(a.t * 1000).toLocaleTimeString('pl-PL')} – ${a.msg}`)) : [h('li', {}, t('live.no_alarms'))]));
      const newest = s.alarms.length ? s.alarms[s.alarms.length - 1].t : 0;
      if (newest > lastAlarm) { if (lastAlarm) announce(s.alarms[s.alarms.length - 1].msg); lastAlarm = newest; }
      masks.replaceChildren(...s.manual_masks.map((m) => h('li', {}, `${m.id}: ${m.box.map((v) => v.toFixed(2)).join(', ')}`,
        h('button', { type: 'button', class: 'secondary', onclick: async () => { await api('DELETE', `/api/live/masks/${m.id}`).catch(showError); refresh(); } }, t('live.remove_mask')))));
    }
    refresh();
    timer = setInterval(refresh, 1000);
    imgTimer = setInterval(() => { img.src = `/api/live/preview.jpg?ts=${Date.now()}`; }, 400);
  }

  await show();
  return () => { clearInterval(timer); clearInterval(imgTimer); };
}
