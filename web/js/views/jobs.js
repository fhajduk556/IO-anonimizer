import { api, confirmDialog, download, fmtDate, fmtDuration, fmtTime, h, page, showError, statusBadge, t, toast } from '../core.js';

function configText(cfg) {
  if (!cfg || !Object.keys(cfg).length) return t('jobs.none');
  const parts = [];
  if (cfg.face) parts.push('FACE');
  if (cfg.txt?.plates || cfg.txt?.other) parts.push(`TXT (${[cfg.txt.plates && t('new.txt_plates'), cfg.txt.other && t('new.txt_other').split(' (')[0]].filter(Boolean).join(', ')})`);
  if (cfg.voice?.mute_pii || cfg.voice?.modify) parts.push('VOICE');
  return parts.join(', ');
}

export async function jobsView() {
  const listBox = h('div', {}, h('p', {}, t('app.loading')));
  page(t('jobs.title'),
    h('div', { class: 'actions' }, h('a', { class: 'btn', href: '#/nowe' }, t('nav.new'))),
    listBox);

  let timer = null;
  let lastJson = '';

  async function refresh(background = false) {
    let jobs;
    try { jobs = await api('GET', '/api/jobs', undefined, { background }); } catch (e) { showError(e); return; }
    const json = JSON.stringify(jobs);
    if (json === lastJson) return;
    lastJson = json;
    const focusId = document.activeElement?.dataset?.fid;
    if (!jobs.length) { listBox.replaceChildren(h('p', {}, t('jobs.empty'))); return; }
    listBox.replaceChildren(...jobs.map(renderJob));
    if (focusId) listBox.querySelector(`[data-fid="${focusId}"]`)?.focus();
  }

  function renderJob(job) {
    const anyReady = job.files.some((f) => f.status === 'gotowe' && f.approved_at);
    const rows = job.files.map((f) => {
      const busy = ['analiza', 'renderowanie'].includes(f.status);
      const prog = busy ? h('div', {},
        h('progress', { max: 100, value: f.progress, 'aria-label': `${t('jobs.progress')} ${f.name || ''}` }),
        h('div', { class: 'small muted' }, `${Math.round(f.progress)}%${f.stage ? ` – ${f.stage}` : ''}${f.eta_s ? ` – ${t('jobs.eta', { time: fmtTime(f.eta_s) })}` : ''}`))
        : null;
      const actions = h('div', { class: 'actions' });
      if (['do przeglądu', 'gotowe'].includes(f.status)) {
        actions.append(h('a', { class: 'btn secondary', href: `#/przeglad/${f.id}`, 'data-fid': `r-${f.id}` }, t('jobs.review')));
      }
      if (f.status === 'gotowe' && f.approved_at) {
        actions.append(h('button', { type: 'button', 'data-fid': `d-${f.id}`, onclick: () => { toast(t('app.disclaimer')); download(`/api/media/${f.id}/download`); } }, t('jobs.download')));
      }
      if (f.status === 'błąd') {
        actions.append(h('button', {
          type: 'button', class: 'secondary', 'data-fid': `p-${f.id}`,
          onclick: async () => {
            try { await api('POST', `/api/media/${f.id}/retry`); toast(t('jobs.retried')); lastJson = ''; refresh(); } catch (e) { showError(e); }
          },
        }, t('jobs.retry')));
      }
      return h('tr', {},
        h('td', {}, f.name || '–', h('div', { class: 'small muted' },
          [f.container?.toUpperCase(), f.width ? `${f.width}×${f.height}` : null, f.duration_s ? fmtTime(f.duration_s) : null].filter(Boolean).join(' · '))),
        h('td', {}, statusBadge(f.status), f.error ? h('div', { class: 'small', role: 'note' }, f.error) : null),
        h('td', {}, prog),
        h('td', {}, actions));
    });
    return h('section', { class: 'panel', 'aria-labelledby': `job-${job.id}` },
      h('h2', { id: `job-${job.id}` }, `${t('jobs.created')}: ${fmtDate(job.created_at)} `, statusBadge(job.status)),
      h('p', { class: 'small muted' },
        `${t('jobs.config')}: ${configText(job.config)} · ${t('jobs.reporter')}: ${job.reporter || t('jobs.none')} · `,
        job.expires_at ? `${t('jobs.expires')}: ${fmtDate(job.expires_at)}` : `${fmtDuration(job.retention_s)}`),
      h('table', {},
        h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, t('jobs.file')), h('th', { scope: 'col' }, t('jobs.status')),
          h('th', { scope: 'col' }, t('jobs.progress')), h('th', { scope: 'col' }, t('jobs.actions')))),
        h('tbody', {}, rows)),
      h('div', { class: 'actions' },
        anyReady ? h('button', { type: 'button', class: 'secondary', onclick: () => download(`/api/jobs/${job.id}/download.zip`) }, t('jobs.zip')) : null,
        job.status !== 'wygasłe' ? h('button', {
          type: 'button', class: 'danger',
          onclick: async () => {
            if (!(await confirmDialog(t('jobs.delete_confirm'), t('jobs.delete'), true))) return;
            try { await api('DELETE', `/api/jobs/${job.id}`); lastJson = ''; refresh(); } catch (e) { showError(e); }
          },
        }, t('jobs.delete')) : null));
  }

  await refresh();
  timer = setInterval(() => refresh(true), 2000);
  return () => clearInterval(timer);
}
