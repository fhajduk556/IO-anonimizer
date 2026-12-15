import { api, h, loadI18n, state, t } from './core.js';
import { loginView } from './views/login.js';
import { jobsView } from './views/jobs.js';
import { newJobView } from './views/newjob.js';
import { reviewView } from './views/review.js';
import { liveView } from './views/live.js';
import { statsView } from './views/stats.js';
import { adminView } from './views/admin.js';
import { recoveryView } from './views/recovery.js';

const routes = [
  { path: /^#\/logowanie$/, view: loginView, public: true },
  { path: /^#\/zadania$/, view: jobsView, roles: ['redaktor'], nav: 'nav.jobs' },
  { path: /^#\/nowe$/, view: newJobView, roles: ['redaktor'], nav: 'nav.new' },
  { path: /^#\/przeglad\/([\w-]+)$/, view: reviewView, roles: ['redaktor'] },
  { path: /^#\/transmisja$/, view: liveView, roles: ['redaktor'], nav: 'nav.live' },
  { path: /^#\/odzyskiwanie$/, view: recoveryView, roles: ['uprawniony'], nav: 'nav.recovery' },
  { path: /^#\/statystyki$/, view: statsView, roles: ['redaktor', 'uprawniony', 'admin'], nav: 'nav.stats' },
  { path: /^#\/admin(?:\/(\w+))?$/, view: adminView, roles: ['admin'], nav: 'nav.admin', href: '#/admin' },
];

const home = { redaktor: '#/zadania', uprawniony: '#/odzyskiwanie', admin: '#/admin' };
let cleanup = null;

function renderNav() {
  const bar = document.getElementById('topbar');
  const nav = document.getElementById('nav');
  const user = document.getElementById('userbox');
  if (!state.user || state.user.must_change_password) { bar.hidden = true; return; }
  bar.hidden = false;
  const items = routes.filter((r) => r.nav && r.roles.includes(state.user.role));
  nav.replaceChildren(h('ul', {}, items.map((r) => {
    const href = r.href || r.path.source.replace(/^\^/, '').replace(/\$$/, '').replace(/\\\//g, '/');
    const current = location.hash.startsWith(href);
    return h('li', {}, h('a', { href, 'aria-current': current ? 'page' : false }, t(r.nav)));
  })));
  user.replaceChildren(
    h('span', {}, t('nav.user', { login: state.user.login, role: t(`role.${state.user.role}`) })),
    h('button', { type: 'button', onclick: logout }, t('nav.logout')),
  );
}

async function logout() {
  try { await api('POST', '/api/auth/logout'); } catch { /* sesja mogła już wygasnąć */ }
  state.user = null;
  location.hash = '#/logowanie';
}

async function route() {
  if (cleanup) { try { cleanup(); } catch { /* ignoruj */ } cleanup = null; }
  const hash = location.hash || '#/';
  if (!state.user && hash !== '#/logowanie') {
    try { state.user = await api('GET', '/api/auth/me'); } catch { state.user = null; }
    if (!state.user) { location.hash = '#/logowanie'; return; }
  }
  if (state.user?.must_change_password && hash !== '#/logowanie') { location.hash = '#/logowanie'; return; }
  const r = routes.find((x) => x.path.test(hash));
  if (!r) { location.hash = state.user ? home[state.user.role] : '#/logowanie'; return; }
  if (!r.public && !r.roles.includes(state.user.role)) { location.hash = home[state.user.role]; return; }
  renderNav();
  const m = hash.match(r.path);
  cleanup = await r.view(...m.slice(1), { onLogin: afterLogin });
}

async function afterLogin() {
  state.user = await api('GET', '/api/auth/me');
  location.hash = home[state.user.role];
}

// automatyczne wylogowanie po bezczynności (WF-06) – serwer i tak egzekwuje limit
let idleTimer;
function resetIdle() {
  clearTimeout(idleTimer);
  if (!state.user) return;
  idleTimer = setTimeout(() => { if (state.user) logout(); }, (state.user.session_idle_s || 1800) * 1000);
}
['click', 'keydown', 'pointermove', 'wheel', 'touchstart'].forEach((e) => window.addEventListener(e, resetIdle, { passive: true }));

await loadI18n();
document.title = t('app.title');
window.addEventListener('hashchange', () => { route(); resetIdle(); });
route();
