import { api, field, h, setTitle, showError, state, t, toast } from '../core.js';

export async function loginView(opts) {
  const main = document.getElementById('main');
  document.getElementById('topbar').hidden = true;
  const box = h('div', { class: 'panel narrow' });
  main.replaceChildren(box);

  function step(title, ...content) {
    setTitle(title);
    box.replaceChildren(h('h1', {}, title), ...content);
    const first = box.querySelector('input, button');
    first?.focus();
  }

  function passwordStep() {
    const login = h('input', { type: 'text', autocomplete: 'username', required: true });
    const pw = h('input', { type: 'password', autocomplete: 'current-password', required: true });
    const form = h('form', {
      onsubmit: async (e) => {
        e.preventDefault();
        try {
          const r = await api('POST', '/api/auth/login', { login: login.value, password: pw.value });
          if (r.next === 'setup') setupStep(); else totpStep();
        } catch (err) { showError(err); pw.value = ''; pw.focus(); }
      },
    }, field(t('login.login'), login), field(t('login.password'), pw),
    h('div', { class: 'actions' }, h('button', { type: 'submit' }, t('login.submit'))));
    step(t('login.title'), form);
  }

  function totpStep() {
    const code = h('input', { type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: '6', pattern: '[0-9]{6}', required: true });
    const rec = h('input', { type: 'text', autocomplete: 'off' });
    const recWrap = h('div', { hidden: true }, field(t('login.recovery'), rec));
    const form = h('form', {
      onsubmit: async (e) => {
        e.preventDefault();
        try {
          const body = recWrap.hidden ? { code: code.value } : { recovery_code: rec.value };
          const r = await api('POST', '/api/auth/totp', body);
          if (r.must_change_password) changeStep(); else opts.onLogin();
        } catch (err) {
          showError(err);
          code.value = '';
          if (err.status === 423 || err.message.includes('zablokowane')) passwordStep(); else code.focus();
        }
      },
    }, h('p', {}, t('login.totp_help')), field(t('login.totp'), code), recWrap,
    h('div', { class: 'actions' },
      h('button', { type: 'submit' }, t('login.verify')),
      h('button', {
        type: 'button', class: 'secondary',
        onclick: () => { recWrap.hidden = !recWrap.hidden; code.required = recWrap.hidden; (recWrap.hidden ? code : rec).focus(); },
      }, t('login.use_recovery'))));
    step(t('login.totp_title'), form);
  }

  async function setupStep() {
    let info;
    try { info = await api('GET', '/api/auth/totp-setup'); } catch (err) { showError(err); return passwordStep(); }
    const code = h('input', { type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: '6', required: true });
    const form = h('form', {
      onsubmit: async (e) => {
        e.preventDefault();
        try {
          const r = await api('POST', '/api/auth/totp-setup', { code: code.value });
          codesStep(r.recovery_codes, r.must_change_password);
        } catch (err) { showError(err); code.value = ''; code.focus(); }
      },
    },
    h('p', {}, t('login.setup_help')),
    h('img', { class: 'qr', src: info.qr, alt: t('login.qr_alt'), width: 220, height: 220 }),
    h('p', {}, h('strong', {}, `${t('login.secret')}: `), h('code', {}, info.secret.match(/.{1,4}/g).join(' '))),
    field(t('login.totp'), code),
    h('div', { class: 'actions' }, h('button', { type: 'submit' }, t('login.verify'))));
    step(t('login.setup_title'), form);
  }

  function codesStep(codes, mustChange) {
    step(t('login.codes_title'),
      h('div', { class: 'alert warn' }, t('login.codes_help')),
      h('div', { class: 'codes', role: 'list' }, codes.map((c) => h('span', { role: 'listitem' }, c))),
      h('div', { class: 'actions' }, h('button', { type: 'button', onclick: () => (mustChange ? changeStep() : opts.onLogin()) }, t('login.codes_done'))));
  }

  function changeStep() {
    const old = h('input', { type: 'password', autocomplete: 'current-password', required: true });
    const n1 = h('input', { type: 'password', autocomplete: 'new-password', minlength: '12', required: true });
    const n2 = h('input', { type: 'password', autocomplete: 'new-password', minlength: '12', required: true });
    const form = h('form', {
      onsubmit: async (e) => {
        e.preventDefault();
        if (n1.value !== n2.value) { toast(t('login.mismatch'), true); n2.focus(); return; }
        try {
          await api('POST', '/api/auth/change-password', { old_password: old.value, new_password: n1.value });
          toast(t('login.changed'));
          opts.onLogin();
        } catch (err) { showError(err); }
      },
    }, field(t('login.old_password'), old), field(t('login.new_password'), n1), field(t('login.new_password2'), n2),
    h('div', { class: 'actions' }, h('button', { type: 'submit' }, t('app.save'))));
    step(t('login.change_title'), form);
  }

  if (state.user?.must_change_password) changeStep(); else passwordStep();
}
