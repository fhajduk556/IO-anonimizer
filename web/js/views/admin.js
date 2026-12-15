import {
  api, checkbox, confirmDialog, dialog, field, fmtBytes, fmtDate, fmtDuration, fmtTime, h, page, promptDialog, showError, state, t, tabs, toast,
} from '../core.js';

const UNITS = [['s', 1], ['min', 60], ['h', 3600], ['d', 86400]];

function retentionInput(label, seconds) {
  let unit = UNITS.slice().reverse().find(([, m]) => seconds % m === 0) || UNITS[0];
  const num = h('input', { type: 'number', min: 1, value: seconds / unit[1] });
  const sel = h('select', { 'aria-label': `${label} – jednostka` }, UNITS.map(([u, m]) => h('option', { value: m, selected: m === unit[1] }, t(`admin.unit_${u}`))));
  return { el: h('div', { class: 'row' }, h('div', {}, field(label, num)), h('div', {}, h('label', { class: 'sr-only' }, 'jednostka'), sel)), value: () => Number(num.value) * Number(sel.value) };
}

export async function adminView(section) {
  const order = ['users', 'reporters', 'settings', 'audit', 'jobs', 'recovery', 'system'];
  const ctl = tabs(order.map((k) => ({
    label: t(`admin.${k}`),
    render: (p) => { p.dataset.k = k; },
    onshow: (p) => { history.replaceState(null, '', `#/admin/${k}`); renderers[k](p); },
  })), Math.max(order.indexOf(section), 0));
  page(t('admin.title'), ctl.el);

  const renderers = { users, reporters, settings, audit, jobs, recovery, system };
  renderers[order[Math.max(order.indexOf(section), 0)]](ctl.panels[Math.max(order.indexOf(section), 0)]);

  // ---------------------------------------------------------------- użytkownicy
  async function users(p) {
    let list = [];
    try { list = await api('GET', '/api/admin/users'); } catch (e) { return showError(e); }
    const login = h('input', { type: 'text', autocomplete: 'off', required: true });
    const role = h('select', {}, ['redaktor', 'uprawniony', 'admin'].map((r) => h('option', { value: r }, t(`role.${r}`))));
    const showPw = (u, pw) => dialog(t('admin.reset_pw'), h('p', {}, t('admin.temp_pw', { login: u, pw })), [{ label: t('app.close'), result: true }]);
    const patch = async (u, body) => {
      try { const r = await api('PATCH', `/api/admin/users/${u.id}`, body); if (r.temp_password) await showPw(u.login, r.temp_password); users(p); } catch (e) { showError(e); }
    };
    p.replaceChildren(
      h('form', {
        class: 'row',
        onsubmit: async (e) => {
          e.preventDefault();
          try { const r = await api('POST', '/api/admin/users', { login: login.value, role: role.value }); await showPw(r.user.login, r.temp_password); users(p); } catch (err) { showError(err); }
        },
      }, h('div', { class: 'grow' }, field(t('login.login'), login)), h('div', {}, field(t('admin.role'), role)), h('button', { type: 'submit' }, t('admin.create'))),
      h('table', {}, h('caption', {}, t('admin.users')),
        h('thead', {}, h('tr', {}, [t('login.login'), t('admin.role'), t('admin.active'), t('admin.totp'), t('jobs.actions')].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', {}, list.map((u) => {
          const roleSel = h('select', { 'aria-label': `${t('admin.role')} ${u.login}`, onchange: (e) => patch(u, { role: e.target.value }) },
            ['redaktor', 'uprawniony', 'admin'].map((r) => h('option', { value: r, selected: r === u.role }, t(`role.${r}`))));
          return h('tr', {},
            h('td', {}, u.login, u.locked ? h('span', { class: 'badge err' }, ` ${t('admin.locked')}`) : null),
            h('td', {}, roleSel),
            h('td', {}, u.active ? t('app.yes') : t('app.no')),
            h('td', {}, u.totp_configured ? t('app.yes') : t('app.no')),
            h('td', {}, h('div', { class: 'actions' },
              h('button', { type: 'button', class: 'secondary', onclick: () => patch(u, { active: !u.active }) }, u.active ? t('admin.deactivate') : t('admin.activate')),
              h('button', { type: 'button', class: 'secondary', onclick: () => patch(u, { reset_password: true }) }, t('admin.reset_pw')),
              h('button', { type: 'button', class: 'secondary', onclick: async () => { if (await confirmDialog(t('admin.reset_2fa_confirm'), t('admin.reset_2fa'), true)) patch(u, { reset_2fa: true }); } }, t('admin.reset_2fa')),
              u.locked ? h('button', { type: 'button', class: 'secondary', onclick: () => patch(u, { unlock: true }) }, t('admin.unlock')) : null)));
        }))));
  }

  // ---------------------------------------------------------------- reporterzy (WF-07, WF-08)
  async function reporters(p) {
    let list = [];
    try { list = await api('GET', '/api/reporters'); } catch (e) { return showError(e); }
    const name = h('input', { type: 'text', required: true });
    const photos = h('input', { type: 'file', multiple: true, accept: '.jpg,.jpeg,.png,image/jpeg,image/png', required: true });
    const consent = checkbox(t('admin.reporter_consent'), false, () => {});
    const result = h('div', { role: 'status' });
    const showRejected = (r) => {
      const rej = r?.rejected || r?.errors || [];
      result.replaceChildren(rej.length ? h('div', { class: 'alert warn' }, h('strong', {}, t('admin.rejected')), h('ul', {}, rej.map((x) => h('li', {}, x)))) : '');
    };
    p.replaceChildren(
      h('form', {
        class: 'panel',
        onsubmit: async (e) => {
          e.preventDefault();
          const fd = new FormData();
          fd.append('name', name.value);
          fd.append('consent', consent.input.checked ? 'true' : 'false');
          for (const f of photos.files) fd.append('photos', f);
          try { const r = await api('POST', '/api/admin/reporters', fd); toast(t('admin.saved')); await reporters(p); showRejected(r); } catch (err) { showError(err); showRejected(err.detail); }
        },
      }, h('h2', {}, t('admin.reporter_add')), field(t('admin.reporter_name'), name), field(t('admin.reporter_photos'), photos), consent.el,
      h('div', { class: 'actions' }, h('button', { type: 'submit' }, t('admin.reporter_add')))),
      result,
      ...list.map((r) => {
        const add = h('input', { type: 'file', multiple: true, accept: '.jpg,.jpeg,.png', class: 'sr-only', id: `add-${r.id}`,
          onchange: async (e) => {
            const fd = new FormData();
            for (const f of e.target.files) fd.append('photos', f);
            try { const res = await api('POST', `/api/admin/reporters/${r.id}/photos`, fd); await reporters(p); showRejected(res); } catch (err) { showError(err); showRejected(err.detail); }
          } });
        return h('section', { class: 'panel', 'aria-label': r.name },
          h('h3', {}, r.name),
          h('p', { class: 'small muted' }, `Zdjęć: ${r.photos} · zgoda: ${fmtDate(r.consent_at)} (${r.consent_by})`),
          h('div', { class: 'thumbs' }, Array.from({ length: r.photos }, (_, i) => h('figure', {},
            h('img', { src: `/api/admin/reporters/${r.id}/photos/${i}`, alt: `${r.name} – zdjęcie ${i + 1}` }),
            r.photos > 3 ? h('button', { type: 'button', class: 'secondary small', onclick: async () => { try { await api('DELETE', `/api/admin/reporters/${r.id}/photos/${i}`); reporters(p); } catch (e) { showError(e); } } }, t('app.delete')) : null))),
          h('div', { class: 'actions' }, add,
            h('button', { type: 'button', class: 'secondary', onclick: () => add.click(), disabled: r.photos >= 10 }, t('admin.reporter_add_photos')),
            h('button', { type: 'button', class: 'secondary', onclick: async () => {
              const n = await promptDialog(t('admin.reporter_name'), t('admin.reporter_name'), 'text');
              if (n) { try { await api('PATCH', `/api/admin/reporters/${r.id}`, { name: n }); reporters(p); } catch (e) { showError(e); } }
            } }, 'Zmień nazwę'),
            h('button', { type: 'button', class: 'danger', onclick: async () => {
              if (await confirmDialog(t('admin.reporter_delete_confirm'), t('app.delete'), true)) { try { await api('DELETE', `/api/admin/reporters/${r.id}`); reporters(p); } catch (e) { showError(e); } }
            } }, t('app.delete'))));
      }));
  }

  // ---------------------------------------------------------------- ustawienia (WF-54, WF-63)
  async function settings(p) {
    let s;
    try { s = await api('GET', '/api/admin/settings'); } catch (e) { return showError(e); }
    const v = s.values;
    const rf = retentionInput(t('admin.retention_files'), v.retention_files_s);
    const rl = retentionInput(t('admin.retention_live'), v.retention_live_s);
    const numKeys = ['face_conf_mask', 'face_conf_review', 'plate_conf_mask', 'plate_conf_review', 'text_conf_mask', 'text_conf_review',
      'reporter_sim_accept', 'reporter_sim_review', 'margin_face', 'margin_plate', 'margin_text', 'hold_s', 'asr_low_conf'];
    const inputs = Object.fromEntries(numKeys.map((k) => [k, h('input', { type: 'number', step: '0.01', min: 0, max: k === 'hold_s' ? 5 : 1, value: v[k] })]));
    const pii = Object.fromEntries(Object.keys(v.pii_categories).map((k) => [k, checkbox(t(`pii.${k}`), v.pii_categories[k], () => {})]));
    p.replaceChildren(h('form', {
      onsubmit: async (e) => {
        e.preventDefault();
        const body = { retention_files_s: rf.value(), retention_live_s: rl.value(), pii_categories: Object.fromEntries(Object.entries(pii).map(([k, c]) => [k, c.input.checked])) };
        for (const k of numKeys) body[k] = Number(inputs[k].value);
        try { await api('PUT', '/api/admin/settings', body); toast(t('admin.saved')); } catch (err) { showError(err); }
      },
    },
    h('fieldset', {}, h('legend', {}, 'Retencja'), h('p', { class: 'small muted' }, t('admin.retention_help')), rf.el, rl.el),
    h('fieldset', {}, h('legend', {}, t('admin.thresholds')), h('div', { class: 'stat-cards' }, numKeys.map((k) => field(t(`tun.${k}`), inputs[k])))),
    h('fieldset', {}, h('legend', {}, t('admin.pii')), Object.values(pii).map((c) => c.el)),
    h('div', { class: 'actions' }, h('button', { type: 'submit' }, t('app.save')))));
  }

  // ---------------------------------------------------------------- dziennik audytu (WF-62)
  async function audit(p, offset = 0) {
    let r;
    try { r = await api('GET', `/api/admin/audit?offset=${offset}&limit=100`); } catch (e) { return showError(e); }
    p.replaceChildren(
      h('p', { class: `alert ${r.chain_ok ? 'ok' : 'err'}` }, r.chain_ok ? t('admin.chain_ok') : t('admin.chain_broken', { id: r.chain_broken_at })),
      h('table', {}, h('caption', {}, `${t('admin.audit')} (${r.total})`),
        h('thead', {}, h('tr', {}, ['#', 'Czas', 'Użytkownik', 'Operacja', 'Obiekt', 'Szczegóły', 'Skrót'].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', {}, r.rows.map((a) => h('tr', {}, h('td', { class: 'num' }, a.id), h('td', {}, fmtDate(a.ts)), h('td', {}, a.user), h('td', {}, a.action),
          h('td', { class: 'small' }, a.object_type ? `${a.object_type}:${(a.object_id || '').slice(0, 8)}` : ''), h('td', { class: 'small' }, JSON.stringify(a.details)), h('td', { class: 'small' }, a.hash))))),
      h('div', { class: 'actions' },
        h('button', { type: 'button', class: 'secondary', disabled: offset === 0, onclick: () => audit(p, Math.max(0, offset - 100)) }, t('admin.prev')),
        h('button', { type: 'button', class: 'secondary', disabled: offset + 100 >= r.total, onclick: () => audit(p, offset + 100) }, t('admin.next'))));
  }

  // ---------------------------------------------------------------- zadania – tylko metadane
  async function jobs(p) {
    let list = [];
    try { list = await api('GET', '/api/admin/jobs'); } catch (e) { return showError(e); }
    p.replaceChildren(h('p', { class: 'small muted' }, 'Administrator widzi wyłącznie metadane zadań, bez dostępu do treści materiałów.'),
      h('table', {}, h('thead', {}, h('tr', {}, ['Utworzono', 'Właściciel', 'Rodzaj', 'Status', 'Pliki', 'Rozmiar', 'Czas', 'Wygasa', ''].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', {}, list.map((j) => h('tr', {}, h('td', {}, fmtDate(j.created_at)), h('td', {}, j.owner), h('td', {}, t(`rec.kind.${j.kind}`)), h('td', {}, t(`status.${j.status}`)),
          h('td', { class: 'num' }, j.files), h('td', { class: 'num' }, fmtBytes(j.size_bytes)), h('td', { class: 'num' }, fmtTime(j.duration_s)), h('td', {}, fmtDate(j.expires_at)),
          h('td', {}, j.status !== 'wygasłe' ? h('button', { type: 'button', class: 'danger', onclick: async () => {
            if (await confirmDialog(t('jobs.delete_confirm'), t('jobs.delete'), true)) { try { await api('DELETE', `/api/jobs/${j.id}`); jobs(p); } catch (e) { showError(e); } }
          } }, t('app.delete')) : ''))))));
  }

  // ---------------------------------------------------------------- wnioski o odzyskanie (WF-50)
  async function recovery(p) {
    let list = [];
    try { list = await api('GET', '/api/recovery'); } catch (e) { return showError(e); }
    const decide = async (r, approve) => {
      const code = await promptDialog(approve ? t('admin.approve') : t('admin.reject'), t('admin.totp_prompt'));
      if (!code) return;
      try { await api('POST', `/api/recovery/${r.id}/decision`, { approve, totp: code }); recovery(p); } catch (e) { showError(e); }
    };
    p.replaceChildren(list.length ? h('table', {}, h('thead', {}, h('tr', {}, ['Złożono', t('rec.requested_by'), 'Zadanie', t('rec.case'), 'Uzasadnienie', 'Status', ''].map((x) => h('th', { scope: 'col' }, x)))),
      h('tbody', {}, list.map((r) => h('tr', {}, h('td', {}, fmtDate(r.created_at)), h('td', {}, r.requested_by), h('td', { class: 'small' }, r.job_id.slice(0, 8)), h('td', {}, r.case_no),
        h('td', { class: 'small' }, r.reason), h('td', {}, t(`rec.status.${r.status}`)),
        h('td', {}, r.status === 'oczekuje' && r.requested_by !== state.user.login ? h('div', { class: 'actions' },
          h('button', { type: 'button', onclick: () => decide(r, true) }, t('admin.approve')),
          h('button', { type: 'button', class: 'danger', onclick: () => decide(r, false) }, t('admin.reject'))) : ''))))) : h('p', {}, t('stats.none')));
  }

  async function system(p) {
    let s;
    try { s = await api('GET', '/api/admin/system'); } catch (e) { return showError(e); }
    const g = s.gpu;
    p.replaceChildren(h('dl', { class: 'metrics' },
      ...[['GPU', g.name || '–'], ['ONNX Runtime', g.onnxruntime], ['Whisper (CTranslate2) na CUDA', g.ctranslate2_cuda ? t('app.yes') : t('app.no')],
        ['Model ASR', s.asr_model], ['NVENC', s.nvenc ? t('app.yes') : t('app.no')], ['NVDEC', s.nvdec ? t('app.yes') : t('app.no')],
        ['Obciążenie GPU', g.util !== null ? `${g.util}%` : '–'], ['Pamięć GPU', g.mem_total_mb ? `${g.mem_used_mb} / ${g.mem_total_mb} MB` : '–'],
        ['Worker', s.worker_busy ? 'przetwarza' : 'bezczynny']].flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, String(v))])),
    h('p', { class: 'small muted' }, `Retencja domyślna: ${fmtDuration(86400)}.`));
  }
}
