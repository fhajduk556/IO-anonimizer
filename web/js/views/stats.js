import { api, checkbox, download, field, fill, fmtBytes, fmtDate, fmtTime, h, page, showError, t } from '../core.js';

const COUNTS = ['words_muted', 'faces', 'plates', 'text_regions', 'voices_modified'];

function fmt(k, v) {
  if (v === null || v === undefined) return '–';
  if (k.startsWith('bytes')) return fmtBytes(v);
  if (k === 'process_s' || k === 'duration_s') return fmtTime(v);
  if (k === 'rtf') return Number(v).toFixed(2);
  if (k === 'avg_fps') return Number(v).toFixed(1);
  return String(Math.round(v * 100) / 100);
}

function cards(obj, keys) {
  return h('div', { class: 'stat-cards' }, keys.map((k) => h('div', { class: 'card' }, h('div', { class: 'v' }, fmt(k, obj[k])), h('div', { class: 'k' }, t(`stats.${k}`)))));
}

export async function statsView() {
  const fileBox = h('section', { class: 'panel', 'aria-labelledby': 'h-sf' });
  const globalBox = h('section', { class: 'panel', 'aria-labelledby': 'h-sg' });
  const showFile = checkbox(t('stats.file'), true, () => { fileBox.hidden = !showFile.input.checked; });
  const showGlobal = checkbox(t('stats.global'), true, () => { globalBox.hidden = !showGlobal.input.checked; });
  page(t('stats.title'),
    h('fieldset', { class: 'panel' }, h('legend', {}, t('stats.scope')), showFile.el, showGlobal.el),
    fileBox, globalBox);

  // ---- dla pliku
  let files = [];
  try { files = await api('GET', '/api/stats/files'); } catch (e) { showError(e); }
  const sel = h('select', { onchange: () => renderFile() }, files.map((f) => h('option', { value: f.id }, `${f.label} – ${fmtDate(f.created_at)}`)));
  const fileDetail = h('div', {});
  function renderFile() {
    const f = files.find((x) => x.id === sel.value);
    if (!f) { fileDetail.replaceChildren(h('p', {}, t('stats.none'))); return; }
    fileDetail.replaceChildren(
      h('h3', {}, 'Zamaskowane i usunięte'), cards(f, COUNTS),
      h('h3', {}, 'Wydajność'), cards(f, ['process_s', 'rtf', 'avg_fps']),
      h('h3', {}, 'Ilość przetworzonych danych'), cards(f, ['bytes_in', 'bytes_out', 'duration_s', 'frames']));
  }
  fill(fileBox, h('h2', { id: 'h-sf' }, t('stats.file')),
    files.length ? field(t('stats.select'), sel) : null, fileDetail,
    h('div', { class: 'actions' }, h('button', { type: 'button', class: 'secondary', onclick: () => download('/api/stats/export.csv?scope=files') }, t('stats.export'))));
  renderFile();

  // ---- globalne
  const days = h('input', { type: 'number', min: 1, max: 3650, value: 30 });
  const gDetail = h('div', {});
  async function renderGlobal() {
    let g;
    try { g = await api('GET', `/api/stats/global?days=${Number(days.value) || 30}`); } catch (e) { showError(e); return; }
    const keys = Object.keys(g.sums);
    gDetail.replaceChildren(
      h('div', { class: 'stat-cards' },
        [[t('stats.files'), g.files], [t('stats.sessions'), g.sessions], [t('stats.rtf_mean'), g.rtf_mean ?? '–'], [t('stats.rtf_median'), g.rtf_median ?? '–'], [t('stats.avg_fps'), g.avg_fps ?? '–']]
          .map(([k, v]) => h('div', { class: 'card' }, h('div', { class: 'v' }, String(v)), h('div', { class: 'k' }, k)))),
      h('table', {}, h('caption', {}, `${t('stats.global')} – ${g.days} dni`),
        h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, ''), h('th', { scope: 'col', class: 'num' }, t('stats.sum')), h('th', { scope: 'col', class: 'num' }, t('stats.avg')))),
        h('tbody', {}, keys.map((k) => h('tr', {}, h('th', { scope: 'row' }, t(`stats.${k}`)), h('td', { class: 'num' }, fmt(k, g.sums[k])), h('td', { class: 'num' }, fmt(k, g.averages[k])))))));
  }
  globalBox.replaceChildren(h('h2', { id: 'h-sg' }, t('stats.global')),
    h('div', { class: 'row' }, field(t('stats.days'), days), h('button', { type: 'button', onclick: renderGlobal }, t('app.refresh')),
      h('button', { type: 'button', class: 'secondary', onclick: () => download(`/api/stats/export.csv?scope=global&days=${Number(days.value) || 30}`) }, t('stats.export'))),
    gDetail);
  renderGlobal();
}
