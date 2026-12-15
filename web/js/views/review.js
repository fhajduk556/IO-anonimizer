import {
  ApiError, api, checkbox, confirmDialog, dialog, download, field, fill, fmtTc, fmtTime, h, nid, page, showError, statusBadge, t, tabs, toast,
} from '../core.js';

// ---- interpolacja prostokątów (zgodna z rendererem po stronie serwera, app/engine/plan.py)
function boxAt(track, time, hold, fps = 25) {
  const half = 0.5 / fps;
  const k = track.keyframes;
  if (!k.length) return null;
  if (track.source === 'manual' && track.end !== undefined) {
    if (time < track.start || time > track.end) return null;
    if (k.length === 1) return k[0].box;
  }
  let lo = 0, hi = k.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (k[m].t <= time) lo = m + 1; else hi = m; }
  const i = lo;
  if (i === 0) return (k[0].t - time <= half) ? k[0].box : null;
  if (i === k.length) return (time - k[k.length - 1].t <= half || track.source === 'manual') ? k[k.length - 1].box : null;
  const a = k[i - 1], b = k[i];
  const gap = b.t - a.t;
  if (gap > hold + Math.max(0.1, 3 * half) && track.source !== 'manual') return null;
  const r = gap > 0 ? (time - a.t) / gap : 0;
  return a.box.map((v, j) => v + (b.box[j] - v) * r);
}

const MARGIN = { face: 0.2, plate: 0.1, text: 0.1 };

function trackSpan(tr) {
  if (tr.source === 'manual' && tr.end !== undefined) return [tr.start, tr.end];
  return [tr.keyframes[0]?.t ?? 0, tr.keyframes[tr.keyframes.length - 1]?.t ?? 0];
}

export async function reviewView(mid) {
  let data;
  try { data = await api('GET', `/api/media/${mid}/plan`); } catch (e) { showError(e); location.hash = '#/zadania'; return; }
  let { plan, review, media } = data;
  let version = data.plan_version;
  const fps = plan.fps || 25;
  const W = plan.width || 1280, H = plan.height || 720;
  const isVideo = media.container !== 'mp3';
  const duration = plan.duration_s || media.duration_s || 1;
  let selected = null; // id ścieżki
  let mode = null; // 'add' | 'edit' | null
  let overlay = 'outline';
  let saveTimer = null;
  let dirty = false;

  // ---------------------------------------------------------------- odtwarzacz
  const video = h('video', { src: `/api/media/${mid}/proxy`, preload: 'auto', 'aria-label': t('review.player'), playsinline: true });
  const canvas = h('canvas', { 'aria-hidden': 'true' });
  const playerWrap = h('div', { class: `player-wrap${isVideo ? '' : ' audio'}` }, video, isVideo ? canvas : null);
  const ctx = canvas.getContext('2d');
  const timeLabel = h('span', { class: 'small', 'aria-live': 'off' }, '0:00');
  const seek = h('input', { type: 'range', min: 0, max: duration, step: 1 / fps, value: 0, 'aria-label': t('review.current') });
  const playBtn = h('button', { type: 'button', onclick: () => (video.paused ? video.play() : video.pause()) }, '▶ / ❚❚');
  const overlaySel = h('select', { onchange: (e) => { overlay = e.target.value; draw(); } },
    h('option', { value: 'outline' }, t('review.overlay_outline')), h('option', { value: 'solid' }, t('review.overlay_solid')));
  const labelsChk = checkbox(t('review.show_labels'), !!plan.config.show_pseudonyms, (e) => { plan.config.show_pseudonyms = e.target.checked; changed(); draw(); });
  const saveState = h('span', { class: 'small muted', role: 'status' });
  const modeHelp = h('p', { class: 'alert info', hidden: true });

  function resizeCanvas() {
    const r = video.getBoundingClientRect();
    canvas.width = Math.max(1, Math.round(r.width * devicePixelRatio));
    canvas.height = Math.max(1, Math.round(r.height * devicePixelRatio));
    draw();
  }
  new ResizeObserver(resizeCanvas).observe(video);

  function draw() {
    if (!isVideo) return;
    const time = video.currentTime;
    const sx = canvas.width / W, sy = canvas.height / H;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (const tr of plan.tracks) {
      const b = boxAt(tr, time, 1.0, fps);
      if (!b) continue;
      const m = tr.source === 'manual' ? 0 : MARGIN[tr.type] ?? 0.1;
      const x = (b[0] - b[2] * m) * sx, y = (b[1] - b[3] * m) * sy, w = b[2] * (1 + 2 * m) * sx, hh = b[3] * (1 + 2 * m) * sy;
      const sel = tr.id === selected;
      if (tr.state === 'masked') {
        if (overlay === 'solid') { ctx.fillStyle = '#000'; ctx.fillRect(x, y, w, hh); }
        ctx.lineWidth = sel ? 4 : 2;
        ctx.strokeStyle = sel ? '#ff9e1b' : (tr.review ? '#ffd400' : '#4da3ff');
        ctx.setLineDash(tr.review ? [6, 4] : []);
        ctx.strokeRect(x, y, w, hh);
      } else {
        ctx.lineWidth = sel ? 4 : 2;
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = tr.state === 'reporter' ? '#2ecc71' : '#ff3b30';
        ctx.strokeRect(x, y, w, hh);
      }
      ctx.setLineDash([]);
      if (plan.config.show_pseudonyms || sel || overlay === 'outline') {
        ctx.font = `${12 * devicePixelRatio}px sans-serif`;
        ctx.fillStyle = 'rgba(0,0,0,.7)';
        const label = tr.pseudonym;
        ctx.fillRect(x, y - 16 * devicePixelRatio, ctx.measureText(label).width + 8, 16 * devicePixelRatio);
        ctx.fillStyle = '#fff';
        ctx.fillText(label, x + 4, y - 4 * devicePixelRatio);
      }
    }
    if (drag) {
      ctx.strokeStyle = '#ff9e1b'; ctx.lineWidth = 3; ctx.setLineDash([8, 4]);
      ctx.strokeRect(drag.x0, drag.y0, drag.x1 - drag.x0, drag.y1 - drag.y0);
      ctx.setLineDash([]);
    }
  }

  function onTime() {
    seek.value = video.currentTime;
    timeLabel.textContent = `${fmtTc(video.currentTime, fps)} / ${fmtTime(duration)}`;
    cursor.style.left = `${(100 * video.currentTime) / duration}%`;
    highlightWord();
    draw();
  }
  let raf = null;
  function loop() { onTime(); raf = video.paused ? null : requestAnimationFrame(loop); }
  video.addEventListener('play', () => { if (!raf) loop(); });
  video.addEventListener('seeked', onTime);
  video.addEventListener('loadedmetadata', () => { resizeCanvas(); onTime(); });
  seek.addEventListener('input', () => { video.currentTime = Number(seek.value); });

  function goTo(time, trackId) {
    video.pause();
    video.currentTime = Math.max(0, Math.min(time + 0.001, duration));
    if (trackId) select(trackId);
  }

  // ---------------------------------------------------------------- rysowanie masek ręcznych
  let drag = null;
  canvas.addEventListener('pointerdown', (e) => {
    if (!mode) return;
    const r = canvas.getBoundingClientRect();
    const x = (e.clientX - r.left) * devicePixelRatio, y = (e.clientY - r.top) * devicePixelRatio;
    drag = { x0: x, y0: y, x1: x, y1: y };
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const r = canvas.getBoundingClientRect();
    drag.x1 = (e.clientX - r.left) * devicePixelRatio; drag.y1 = (e.clientY - r.top) * devicePixelRatio;
    draw();
  });
  canvas.addEventListener('pointerup', () => {
    if (!drag) return;
    const sx = W / canvas.width, sy = H / canvas.height;
    const x = Math.min(drag.x0, drag.x1) * sx, y = Math.min(drag.y0, drag.y1) * sy;
    const w = Math.abs(drag.x1 - drag.x0) * sx, hh = Math.abs(drag.y1 - drag.y0) * sy;
    drag = null;
    if (w > 4 && hh > 4) finishDraw([x, y, w, hh]); else draw();
  });

  function setMode(m) {
    mode = m;
    modeHelp.hidden = !m;
    modeHelp.textContent = m === 'add' ? t('review.add_mask_help') : m === 'edit' ? t('review.edit_box_help') : '';
    if (m) video.pause();
  }

  async function finishDraw(box) {
    const m = mode;
    setMode(null);
    const now = video.currentTime;
    if (m === 'edit' && selected) {
      const tr = plan.tracks.find((x) => x.id === selected);
      const k = tr.keyframes.filter((kf) => Math.abs(kf.t - now) > 0.5 / fps);
      k.push({ t: now, box });
      k.sort((a, b) => a.t - b.t);
      tr.keyframes = k;
      changed(); draw();
      return;
    }
    const start = h('input', { type: 'number', step: '0.04', min: 0, max: duration, value: now.toFixed(2) });
    const end = h('input', { type: 'number', step: '0.04', min: 0, max: duration, value: Math.min(now + 5, duration).toFixed(2) });
    const type = h('select', {}, ['face', 'plate', 'text'].map((v) => h('option', { value: v }, t(`review.type.${v}`))));
    const ok = await dialog(t('review.add_mask'), h('div', {}, field(t('review.mask_start'), start), field(t('review.mask_end'), end), field(t('review.mask_type'), type)), [
      { label: t('app.cancel'), class: 'secondary', result: false },
      { label: t('app.save'), result: true },
    ]);
    if (ok !== true) { draw(); return; }
    const s = Number(start.value), e = Number(end.value);
    if (!(e > s)) { toast('Koniec musi być późniejszy niż początek.', true); return; }
    const id = `M-${Date.now().toString(36)}`;
    plan.tracks.push({ id, pseudonym: '', type: type.value, state: 'masked', source: 'manual', conf: 1, review: false, start: s, end: e, keyframes: [{ t: s, box }] });
    selected = id;
    changed(); renderAll();
  }

  // ---------------------------------------------------------------- oś czasu
  const cursor = h('div', { class: 'tl-cursor' });
  const timeline = h('div', { class: 'timeline', role: 'list', 'aria-label': t('review.timeline') });
  function renderTimeline() {
    const rows = plan.tracks.slice().sort((a, b) => trackSpan(a)[0] - trackSpan(b)[0]).map((tr) => {
      const [s, e] = trackSpan(tr);
      const bar = h('button', {
        type: 'button', class: `tl-bar ${tr.state === 'reporter' ? 'reporter' : tr.state === 'unmasked' ? 'unmasked' : ''} ${tr.review && !tr.resolved ? 'review' : ''}`,
        'aria-label': `${tr.pseudonym}, ${fmtTime(s)}–${fmtTime(e)}`,
        onclick: () => goTo(s, tr.id),
      });
      bar.style.left = `${(100 * s) / duration}%`;
      bar.style.width = `${Math.max((100 * (e - s)) / duration, 0.4)}%`;
      return h('div', { class: 'tl-row', role: 'listitem' }, h('span', { class: 'lbl' }, tr.pseudonym), bar);
    });
    timeline.replaceChildren(cursor, ...rows);
  }

  // ---------------------------------------------------------------- panele boczne
  function select(id) {
    selected = id;
    renderTracks();
    draw();
    tracksPanel?.querySelector(`[data-track="${id}"]`)?.scrollIntoView({ block: 'nearest' });
  }

  async function setState(tr, state) {
    if (state === 'unmasked' && tr.state !== 'unmasked') {
      if (!(await confirmDialog(t('review.unmask_confirm', { name: tr.pseudonym }), t('review.unmask'), true))) return;
    }
    tr.state = state;
    tr.resolved = true;
    changed(); renderAll();
  }

  let itemsPanel, tracksPanel, transcriptPanel, speakersPanel;

  function renderItems() {
    if (!itemsPanel) return;
    if (!review.length) { itemsPanel.replaceChildren(h('p', {}, t('review.items_none'))); return; }
    itemsPanel.replaceChildren(h('ul', { class: 'list' }, review.map((it) => {
      const tr = it.track ? plan.tracks.find((x) => x.id === it.track) : null;
      const label = t(`review.flag.${it.type}`);
      const resolve = () => {
        if (tr) tr.resolved = true;
        else if (it.flag !== undefined) plan.flags[it.flag].resolved = true;
        else if (it.type === 'uncertain_mute') { const m = plan.mute.find((x) => x.w === it.w); if (m) m.resolved = true; }
        else if (it.type === 'reporter_voice') plan.reporter.speaker_confirmed = true;
        changed(true);
      };
      return h('li', {},
        h('span', { class: 'badge warn' }, label),
        h('span', {}, `${fmtTime(it.t)} ${it.label || ''}`),
        h('button', { type: 'button', class: 'secondary', onclick: () => { goTo(it.t || 0, it.track); if (it.type === 'reporter_voice') tabCtl.select(3); } }, t('review.go')),
        tr ? h('button', { type: 'button', class: 'secondary', onclick: () => setState(tr, tr.state === 'masked' ? 'unmasked' : 'masked') },
          tr.state === 'masked' ? t('review.unmask') : t('review.mask')) : null,
        h('button', { type: 'button', onclick: resolve }, t('review.resolve')));
    })));
  }

  function renderTracks() {
    if (!tracksPanel) return;
    const list = h('ul', { class: 'list' }, plan.tracks.map((tr) => {
      const [s, e] = trackSpan(tr);
      const st = tr.state === 'reporter' ? h('span', { class: 'badge ok' }, t('review.reporter'))
        : tr.state === 'unmasked' ? h('span', { class: 'badge err' }, t('review.unmasked')) : h('span', { class: 'badge info' }, t('review.masked'));
      return h('li', { class: tr.id === selected ? 'selected' : '', 'data-track': tr.id },
        h('button', { type: 'button', class: 'secondary', onclick: () => goTo(s, tr.id), 'aria-pressed': String(tr.id === selected) }, tr.pseudonym),
        h('span', { class: 'small' }, `${t(`review.type.${tr.type}`)} · ${fmtTime(s)}–${fmtTime(e)} · ${Math.round((tr.conf || 0) * 100)}%`),
        st,
        tr.state !== 'masked'
          ? h('button', { type: 'button', class: 'secondary', onclick: () => setState(tr, 'masked') }, t('review.mask'))
          : h('button', { type: 'button', class: 'secondary', onclick: () => setState(tr, 'unmasked') }, t('review.unmask')),
        tr.source === 'manual' ? h('button', {
          type: 'button', class: 'danger', onclick: () => { plan.tracks = plan.tracks.filter((x) => x !== tr); changed(); renderAll(); },
        }, t('app.delete')) : null);
    }));
    tracksPanel.replaceChildren(
      h('div', { class: 'actions' },
        isVideo ? h('button', { type: 'button', onclick: () => setMode('add') }, t('review.add_mask')) : null,
        isVideo ? h('button', { type: 'button', class: 'secondary', disabled: !selected, onclick: () => setMode('edit') }, t('review.edit_box')) : null),
      list);
  }

  // ---- transkrypcja (WF-37)
  const wordEls = [];
  function muteFor(i) { return plan.mute.find((m) => m.w === i); }
  function toggleWord(i) {
    const w = plan.words[i];
    const m = muteFor(i);
    if (m) m.state = m.state === 'muted' ? 'unmuted' : 'muted';
    else plan.mute.push({ w: i, start: w.start, end: w.end, text: w.text, category: 'ręczne', speaker: w.speaker, state: 'muted', source: 'manual' });
    if (m) m.resolved = true;
    changed();
    renderWord(i);
  }
  function renderWord(i) {
    const el = wordEls[i];
    if (!el) return;
    const m = muteFor(i);
    const muted = m?.state === 'muted';
    el.classList.toggle('muted', muted);
    el.setAttribute('aria-pressed', String(muted));
    el.title = muted ? `${t('review.unmute_word')} (${m.category})` : t('review.mute_word');
  }
  let lastWord = -1;
  function highlightWord() {
    if (!plan.words.length) return;
    const time = video.currentTime;
    let idx = -1;
    for (let i = Math.max(0, lastWord - 2); i < plan.words.length; i++) {
      if (plan.words[i].start <= time && time <= plan.words[i].end + 0.05) { idx = i; break; }
      if (plan.words[i].start > time) break;
    }
    if (idx === lastWord) return;
    wordEls[lastWord]?.classList.remove('current');
    wordEls[idx]?.classList.add('current');
    lastWord = idx;
  }
  function renderTranscript() {
    if (!transcriptPanel) return;
    if (!plan.words.length) { transcriptPanel.replaceChildren(h('p', {}, t('review.no_audio'))); return; }
    const box = h('div', { class: 'transcript', lang: 'pl' });
    let lastSpeaker = null;
    plan.words.forEach((w, i) => {
      if (w.speaker !== lastSpeaker) {
        const sp = plan.speakers.find((s) => s.id === w.speaker);
        box.append(h('span', { class: 'seg-head' }, `${w.speaker}${sp?.role === 'reporter' ? ` (${t('review.reporter')})` : ''} · ${fmtTime(w.start)}`));
        lastSpeaker = w.speaker;
      }
      const el = h('button', {
        type: 'button', class: `word${w.prob < 0.5 ? ' low' : ''}`, lang: w.lang,
        onclick: (e) => { if (e.shiftKey || e.ctrlKey) goTo(w.start); else { toggleWord(i); } },
        ondblclick: () => goTo(w.start),
      }, w.text);
      wordEls[i] = el;
      box.append(el, ' ');
      renderWord(i);
    });
    const ms = h('input', { type: 'number', step: '0.1', min: 0, value: '0' });
    const me = h('input', { type: 'number', step: '0.1', min: 0, value: '0' });
    transcriptPanel.replaceChildren(
      h('p', { class: 'small muted' }, 'Kliknij słowo, aby je wyciszyć lub przywrócić. Shift+klik lub dwuklik – przejście do słowa.'),
      h('details', {}, h('summary', {}, t('review.add_mute')),
        h('div', { class: 'row' }, field(t('review.mask_start'), ms), field(t('review.mask_end'), me),
          h('button', {
            type: 'button', onclick: () => {
              const s = Number(ms.value), e = Number(me.value);
              if (!(e > s)) { toast('Koniec musi być późniejszy niż początek.', true); return; }
              plan.mute.push({ w: null, start: s, end: e, text: '', category: 'ręczne', state: 'muted', source: 'manual' });
              changed(); toast(t('review.saved'));
            },
          }, t('review.mute_word')))),
      box,
      h('h3', {}, 'Wyciszenia zakresów'),
      h('ul', { class: 'list' }, plan.mute.filter((m) => m.w === null || m.w === undefined).map((m) => h('li', {},
        `${fmtTc(m.start, fps)}–${fmtTc(m.end, fps)}`,
        h('button', { type: 'button', class: 'secondary', onclick: () => { m.state = m.state === 'muted' ? 'unmuted' : 'muted'; changed(); renderTranscript(); } },
          m.state === 'muted' ? t('review.unmute_word') : t('review.mute_word'))))));
  }

  // ---- mówcy (WF-30)
  let sampleStop = null;
  function renderSpeakers() {
    if (!speakersPanel) return;
    if (!plan.speakers.length) { speakersPanel.replaceChildren(h('p', {}, t('review.no_audio'))); return; }
    const confirm = checkbox(t('review.confirm_voice'), !!plan.reporter.speaker_confirmed, (e) => { plan.reporter.speaker_confirmed = e.target.checked; changed(true); });
    speakersPanel.replaceChildren(h('ul', { class: 'list' }, plan.speakers.map((sp) => {
      const id = nid('sp');
      const sel = h('select', {
        id,
        onchange: (e) => {
          plan.speakers.forEach((x) => { if (e.target.value === 'reporter' && x !== sp) x.role = 'other'; });
          sp.role = e.target.value;
          plan.reporter.speaker = plan.speakers.find((x) => x.role === 'reporter')?.id || null;
          changed(); renderSpeakers(); renderTranscript();
        },
      }, h('option', { value: 'other', selected: sp.role === 'other' }, t('review.speaker_other')),
      h('option', { value: 'reporter', selected: sp.role === 'reporter' }, t('review.speaker_reporter')));
      return h('li', {},
        h('strong', {}, sp.id), h('span', { class: 'small' }, `${fmtTime(sp.talk_s)}`),
        plan.reporter.proposed_speaker === sp.id ? h('span', { class: 'badge info' }, t('review.speaker_proposed')) : null,
        h('label', { for: id, class: 'sr-only' }, `${t('review.speaker_role')} ${sp.id}`), sel,
        h('button', {
          type: 'button', class: 'secondary',
          onclick: () => {
            clearTimeout(sampleStop);
            video.currentTime = sp.sample[0];
            video.play();
            sampleStop = setTimeout(() => video.pause(), (sp.sample[1] - sp.sample[0]) * 1000);
          },
        }, t('review.speaker_listen')));
    })), confirm.el,
    h('p', { class: 'small muted' }, 'Odsłuch próbki odtwarza oryginalny głos z podglądu. W pliku wynikowym głosy osób innych niż reporter są zmodyfikowane.'));
  }

  const tabCtl = tabs([
    { label: t('review.items'), render: (p) => { itemsPanel = p; renderItems(); } },
    { label: t('review.tracks'), render: (p) => { tracksPanel = p; renderTracks(); } },
    { label: t('review.transcript'), render: (p) => { transcriptPanel = p; renderTranscript(); } },
    { label: t('review.speakers'), render: (p) => { speakersPanel = p; renderSpeakers(); } },
  ]);

  function renderAll() { renderTimeline(); renderItems(); renderTracks(); draw(); }

  // ---------------------------------------------------------------- zapis i zatwierdzenie
  function changed(rerenderItems = false) {
    dirty = true;
    saveState.textContent = t('review.saving');
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 700);
    if (rerenderItems) renderItems();
  }

  async function save() {
    if (!dirty) return true;
    dirty = false;
    try {
      const r = await api('PUT', `/api/media/${mid}/plan`, { plan, plan_version: version });
      version = r.plan_version;
      review = r.review;
      const sel = selected;
      plan.tracks.forEach((tr) => { const n = r.plan.tracks.find((x) => x.id === tr.id); if (n) tr.pseudonym = n.pseudonym; });
      selected = sel;
      saveState.textContent = t('review.saved');
      if (r.status && r.status !== media.status) { media.status = r.status; media.approved_at = null; renderStatus(); }
      renderItems(); renderTimeline();
      return true;
    } catch (e) {
      dirty = true;
      saveState.textContent = '';
      if (e.status === 409) toast(t('review.conflict'), true); else showError(e);
      return false;
    }
  }

  const statusBox = h('div', {});
  const approveBtn = h('button', { type: 'button', class: 'big', onclick: () => approve(false) }, t('review.approve'));
  function renderStatus() {
    approveBtn.disabled = !['do przeglądu', 'błąd'].includes(media.status);
    fill(statusBox,
      h('p', {}, statusBadge(media.status), ' ', h('span', { class: 'small muted' }, `${media.name || ''} · ${media.width ? `${media.width}×${media.height} · ` : ''}${fmtTime(duration)}`)),
      h('div', { class: 'alert warn' }, t('app.disclaimer')),
      media.status === 'gotowe' && media.approved_at
        ? h('div', { class: 'alert ok' }, t('review.ready_download'), ' ',
          h('button', { type: 'button', onclick: () => download(`/api/media/${mid}/download`) }, t('jobs.download')))
        : null);
  }

  async function approve(confirm = false) {
    clearTimeout(saveTimer);
    // nie zatwierdzamy planu, którego ostatnia wersja nie trafiła na serwer
    if (!(await save())) return;
    try {
      if (media.status === 'błąd') media = { ...media, ...(await api('POST', `/api/media/${mid}/retry`)) };
      const m = await api('POST', `/api/media/${mid}/approve`, { confirm_unresolved: confirm });
      media = { ...media, ...m };
      toast(t('review.approved'));
      location.hash = '#/zadania';
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.detail?.unresolved) {
        if (await confirmDialog(t('review.approve_warn', { n: e.detail.unresolved }), t('review.approve'))) approve(true);
      } else showError(e);
    }
  }

  // ---------------------------------------------------------------- skróty klawiaturowe
  function onKey(e) {
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement?.tagName)) return;
    if (document.getElementById('dialog').open) return;
    if (e.key === ' ' && document.activeElement?.tagName !== 'BUTTON') { e.preventDefault(); video.paused ? video.play() : video.pause(); }
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      if (document.activeElement?.getAttribute('role') === 'tab') return;
      e.preventDefault();
      const d = (e.shiftKey ? 1 / fps : 1) * (e.key === 'ArrowRight' ? 1 : -1);
      video.pause();
      video.currentTime = Math.max(0, Math.min(video.currentTime + d, duration));
    }
    if (e.key === 'Escape' && mode) { setMode(null); drag = null; draw(); }
  }
  document.addEventListener('keydown', onKey);

  renderStatus();
  page(t('review.title'), statusBox,
    h('div', { class: 'review-layout' },
      h('section', { 'aria-label': t('review.player') },
        playerWrap,
        h('div', { class: 'controls' }, playBtn, seek, timeLabel),
        h('div', { class: 'controls' }, field(t('review.overlay'), overlaySel), labelsChk.el, saveState),
        modeHelp,
        h('p', { class: 'small muted' }, t('review.keys')),
        isVideo ? h('div', {}, h('h2', {}, t('review.timeline')), timeline) : null),
      h('section', { class: 'side', 'aria-label': t('review.items') },
        tabCtl.el,
        h('div', { class: 'actions' }, approveBtn))));
  renderTimeline();

  return () => {
    document.removeEventListener('keydown', onKey);
    if (dirty) save();
    video.pause();
    video.removeAttribute('src');
    video.load();
  };
}
