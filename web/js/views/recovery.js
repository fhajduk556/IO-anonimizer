import { api, download, field, fmtDate, h, page, showError, t, toast } from '../core.js';

export async function recoveryView() {
  const jobsBox = h('section', { class: 'panel', 'aria-labelledby': 'h-rj' });
  const mineBox = h('section', { class: 'panel', 'aria-labelledby': 'h-rm' });
  page(t('rec.title'), h('p', { class: 'alert info' }, t('rec.help')), jobsBox, mineBox);

  async function renderJobs() {
    let jobs = [];
    try { jobs = await api('GET', '/api/recovery/jobs'); } catch (e) { return showError(e); }
    const sel = h('select', { required: true }, jobs.map((j) => h('option', { value: j.id },
      `${fmtDate(j.created_at)} · ${t(`rec.kind.${j.kind}`)} · ${t('rec.owner')}: ${j.owner} · plików: ${j.files} · wygasa: ${fmtDate(j.expires_at)}`)));
    const reason = h('textarea', { required: true, minlength: '20' });
    const caseNo = h('input', { type: 'text', required: true });
    const totp = h('input', { type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: '6', required: true });
    jobsBox.replaceChildren(h('h2', { id: 'h-rj' }, t('rec.request')),
      jobs.length ? h('form', {
        onsubmit: async (e) => {
          e.preventDefault();
          try {
            await api('POST', '/api/recovery', { job_id: sel.value, reason: reason.value, case_no: caseNo.value, totp: totp.value });
            toast(t('rec.sent')); reason.value = ''; caseNo.value = ''; totp.value = ''; renderMine();
          } catch (err) { showError(err); }
        },
      }, field(t('rec.jobs'), sel), field(t('rec.reason'), reason), field(t('rec.case'), caseNo), field(t('rec.totp'), totp),
      h('div', { class: 'actions' }, h('button', { type: 'submit' }, t('rec.submit')))) : h('p', {}, t('stats.none')));
  }

  async function renderMine() {
    let list = [];
    try { list = await api('GET', '/api/recovery'); } catch (e) { return showError(e); }
    mineBox.replaceChildren(h('h2', { id: 'h-rm' }, t('rec.mine')),
      list.length ? h('table', {}, h('thead', {}, h('tr', {}, ['Złożono', t('rec.case'), 'Status', 'Zatwierdził', ''].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', {}, list.map((r) => h('tr', {}, h('td', {}, fmtDate(r.created_at)), h('td', {}, r.case_no), h('td', {}, t(`rec.status.${r.status}`)),
          h('td', {}, r.approved_by || '–'),
          h('td', {}, r.status === 'zatwierdzony' && !r.token_expires_at ? h('button', {
            type: 'button',
            onclick: async () => {
              try {
                const l = await api('POST', `/api/recovery/${r.id}/link`);
                download(l.url);
                renderMine();
              } catch (e) { showError(e); }
            },
          }, `${t('rec.link')} – ${t('rec.download')}`) : ''))))) : h('p', {}, t('stats.none')));
  }

  renderJobs();
  renderMine();
}
