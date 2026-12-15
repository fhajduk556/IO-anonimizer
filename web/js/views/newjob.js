import { api, checkbox, field, fmtBytes, fmtDuration, h, page, showError, statusBadge, t, toast } from '../core.js';

const ALLOWED = ['mp4', 'mov', 'mp3'];
const MAX_SIZE = 20 * 1024 ** 3;

export async function newJobView() {
  let job = null;
  const files = []; // {file, id, received, status, error, el, abort}
  let stopped = false;

  const cfg = { face: true, txt: { plates: true, other: true }, voice: { mute_pii: true, modify: true }, show_pseudonyms: false };
  let reporters = [];
  let retention = 24 * 3600;
  try {
    reporters = await api('GET', '/api/reporters');
    retention = (await api('GET', '/api/jobs/defaults')).retention_s;
  } catch (e) { showError(e); }

  const fileInput = h('input', { type: 'file', multiple: true, accept: '.mp4,.mov,.mp3,video/mp4,video/quicktime,audio/mpeg', class: 'sr-only', id: 'file-input', onchange: (e) => addFiles(e.target.files) });
  const listEl = h('ul', { class: 'list', 'aria-label': t('new.files') });
  const drop = h('div', {
    class: 'dropzone',
    ondragover: (e) => { e.preventDefault(); drop.classList.add('over'); },
    ondragleave: () => drop.classList.remove('over'),
    ondrop: (e) => { e.preventDefault(); drop.classList.remove('over'); addFiles(e.dataTransfer.files); },
  }, h('p', {}, t('new.drop')), fileInput,
  h('button', { type: 'button', onclick: () => fileInput.click() }, t('new.add')));

  // ---- konfiguracja (WF-11)
  const face = checkbox(t('new.face'), cfg.face, (e) => { cfg.face = e.target.checked; sync(); });
  const txt = checkbox(t('new.txt'), true, (e) => { cfg.txt.plates = cfg.txt.other = e.target.checked; plates.input.checked = other.input.checked = e.target.checked; sync(); });
  const plates = checkbox(t('new.txt_plates'), true, (e) => { cfg.txt.plates = e.target.checked; sync(); });
  const other = checkbox(t('new.txt_other'), true, (e) => { cfg.txt.other = e.target.checked; sync(); });
  const voice = checkbox(t('new.voice'), true, (e) => { cfg.voice.mute_pii = cfg.voice.modify = e.target.checked; mute.input.checked = mod.input.checked = e.target.checked; sync(); });
  const mute = checkbox(t('new.voice_mute'), true, (e) => { cfg.voice.mute_pii = e.target.checked; sync(); });
  const mod = checkbox(t('new.voice_modify'), true, (e) => { cfg.voice.modify = e.target.checked; sync(); });
  const labels = checkbox(t('new.labels'), false, (e) => { cfg.show_pseudonyms = e.target.checked; });
  const mp3Note = h('p', { class: 'alert info', hidden: true }, t('new.mp3_note'));
  const reporterSel = h('select', {}, h('option', { value: '' }, t('new.reporter_none')),
    reporters.map((r) => h('option', { value: r.id }, r.name)));
  const retentionEl = h('p', { class: 'small' });
  const startBtn = h('button', { type: 'button', class: 'big', onclick: start }, t('new.start'));
  const errEl = h('p', { class: 'alert err', hidden: true, role: 'alert' });

  function sync() {
    txt.input.checked = cfg.txt.plates || cfg.txt.other;
    txt.input.indeterminate = cfg.txt.plates !== cfg.txt.other;
    voice.input.checked = cfg.voice.mute_pii || cfg.voice.modify;
    voice.input.indeterminate = cfg.voice.mute_pii !== cfg.voice.modify;
    const onlyMp3 = files.length > 0 && files.every((f) => f.file.name.toLowerCase().endsWith('.mp3'));
    for (const c of [face, txt, plates, other]) c.input.disabled = onlyMp3;
    mp3Note.hidden = !files.some((f) => f.file.name.toLowerCase().endsWith('.mp3'));
    const any = cfg.voice.mute_pii || cfg.voice.modify || (!onlyMp3 && (cfg.face || cfg.txt.plates || cfg.txt.other));
    errEl.hidden = any;
    errEl.textContent = any ? '' : t('new.need_one');
    const uploading = files.some((f) => ['przesyłanie', 'walidacja', 'oczekuje'].includes(f.status));
    const valid = files.some((f) => f.status === 'przesłane');
    startBtn.disabled = !any || uploading || !valid;
  }

  page(t('new.title'),
    h('section', { class: 'panel', 'aria-labelledby': 'h-files' }, h('h2', { id: 'h-files' }, t('new.files')), drop, listEl),
    h('section', { class: 'panel', 'aria-labelledby': 'h-cfg' }, h('h2', { id: 'h-cfg' }, t('new.config')),
      h('fieldset', {}, h('legend', {}, 'FACE'), face.el, h('p', { class: 'small muted sub' }, t('new.face_help'))),
      h('fieldset', {}, h('legend', {}, 'TXT'), txt.el, h('div', { class: 'sub' }, plates.el, other.el)),
      h('fieldset', {}, h('legend', {}, 'VOICE'), voice.el, h('div', { class: 'sub' }, mute.el, mod.el)),
      mp3Note, labels.el,
      field(t('new.reporter'), reporterSel),
      retentionEl, errEl,
      h('div', { class: 'actions' }, startBtn)));

  function setRetention(s) {
    retention = s;
    retentionEl.replaceChildren(t('new.retention', { time: fmtDuration(s) }),
      s < 3600 ? h('span', { class: 'badge warn' }, ` ${t('new.retention_warn')}`) : '');
  }
  setRetention(retention);

  async function ensureJob() {
    if (!job) {
      job = await api('POST', '/api/jobs');
      setRetention(job.retention_s);
    }
    return job;
  }

  function renderItem(it) {
    const prog = h('progress', { max: 100, value: 0, 'aria-label': `${t('new.uploading', { pct: '' })} ${it.file.name}` });
    const status = h('span', {});
    const msg = h('span', { class: 'small' });
    const retry = h('button', { type: 'button', class: 'secondary', hidden: true, onclick: () => upload(it) }, t('new.retry'));
    const remove = h('button', {
      type: 'button', class: 'secondary',
      onclick: async () => {
        it.removed = true;
        it.abort?.abort();
        // plik przesłany (lub przesyłany) na serwer musi zniknąć także z zadania
        if (it.id) {
          try { await api('DELETE', `/api/media/${it.id}`); } catch (e) { if (e.status !== 404) { showError(e); return; } }
        }
        files.splice(files.indexOf(it), 1); it.el.remove(); sync();
      },
    }, t('new.remove'));
    it.el = h('li', {}, h('strong', {}, it.file.name), h('span', { class: 'muted small' }, fmtBytes(it.file.size)), status, h('div', { class: 'grow' }, prog), msg, retry, remove);
    it.update = () => {
      prog.value = it.file.size ? (100 * it.received) / it.file.size : 0;
      status.replaceChildren(statusBadge(it.status === 'oczekuje' ? 'przesyłanie' : it.status));
      msg.textContent = it.error || (it.status === 'przesyłanie' ? t('new.uploading', { pct: Math.floor(prog.value) }) : '');
      retry.hidden = it.status !== 'przerwane';
      sync();
    };
    listEl.append(it.el);
    it.update();
  }

  async function addFiles(list) {
    for (const file of list) {
      if (files.length >= 10) { toast(t('new.too_many'), true); break; }
      const ext = file.name.split('.').pop().toLowerCase();
      const it = { file, id: null, received: 0, status: 'oczekuje', error: null };
      files.push(it);
      renderItem(it);
      if (!ALLOWED.includes(ext)) { it.status = 'odrzucony'; it.error = t('new.bad_format'); it.update(); continue; }
      if (file.size >= MAX_SIZE) { it.status = 'odrzucony'; it.error = t('new.too_big'); it.update(); continue; }
      upload(it);
    }
    fileInput.value = '';
  }

  // Wysyłanie wznawialne fragmentami (WF-09): po przerwaniu serwer podaje liczbę przyjętych bajtów.
  async function upload(it) {
    try {
      await ensureJob();
      if (!it.id) {
        const r = await api('POST', `/api/jobs/${job.id}/files`, { name: it.file.name, size: it.file.size });
        it.id = r.id; it.chunk = r.chunk_size;
      } else {
        const st = await api('GET', `/api/media/${it.id}/upload`);
        it.received = st.received_bytes;
      }
      it.status = 'przesyłanie'; it.error = null; it.update();
      let failures = 0;
      while (it.received < it.file.size && !stopped && !it.removed) {
        const end = Math.min(it.received + it.chunk, it.file.size);
        const blob = it.file.slice(it.received, end);
        it.abort = new AbortController();
        try {
          const r = await api('PUT', `/api/media/${it.id}/upload?offset=${it.received}`, blob, { signal: it.abort.signal });
          it.received = r.received_bytes; failures = 0; it.update();
        } catch (e) {
          if (e.status === 409 && e.detail?.received_bytes !== undefined) { it.received = e.detail.received_bytes; continue; }
          if (e.status && e.status < 500) throw e;
          if (++failures > 5) throw e;
          await new Promise((res) => setTimeout(res, 1500 * failures));
          const st = await api('GET', `/api/media/${it.id}/upload`).catch(() => null);
          if (st) it.received = st.received_bytes;
        }
      }
      if (it.removed) return;
      it.status = 'walidacja'; it.update();
      while (!stopped && !it.removed) {
        await new Promise((res) => setTimeout(res, 1000));
        const st = await api('GET', `/api/media/${it.id}/upload`);
        if (st.status !== 'walidacja') {
          const j = await api('GET', `/api/jobs/${job.id}`);
          const f = j.files.find((x) => x.id === it.id);
          it.status = f.status; it.error = f.error; it.update();
          break;
        }
      }
    } catch (e) {
      if (e.name === 'AbortError') return;
      it.status = e.status ? 'odrzucony' : 'przerwane';
      it.error = e.message;
      it.update();
    }
  }

  async function start() {
    if (files.some((f) => ['przesyłanie', 'walidacja'].includes(f.status))) { toast(t('new.wait'), true); return; }
    try {
      await api('POST', `/api/jobs/${job.id}/start`, { config: cfg, reporter_id: reporterSel.value || null });
      toast(t('new.started'));
      location.hash = '#/zadania';
    } catch (e) { showError(e); }
  }

  sync();
  return () => { stopped = true; files.forEach((f) => f.abort?.abort()); };
}
