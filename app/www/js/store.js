// 全局状态：视图、主题、侧栏折叠、分组折叠（localStorage 持久化）
const LS = {
  theme: 'fnpanel-theme',
  sidebar: 'fnpanel-sidebar',
  groups: 'fnpanel-groups',
};

function load(key, fallback) {
  try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; }
  catch { return fallback; }
}
function save(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* 存储不可用时静默降级 */ }
}

const DEFAULT_GROUPS = { overview: true, ops: true, security: true, extend: true, accounts: true, settings: true };

export const state = {
  view: 'overview',
  theme: load(LS.theme, 'dark'),
  collapsed: load(LS.sidebar, false),
  // v1.3：旧分组键（b1–b5/system）被忽略，新键默认展开，保证升级后导航不消失
  groups: { ...DEFAULT_GROUPS, ...load(LS.groups, {}) },
  data: { metrics: null, services: null, logs: null, plugins: null, users: null, matrix: null, audit: null },
  svcFilter: 'all',
  logLevel: 'ALL',
  userScope: 'all',
};

export function setTheme(theme) {
  state.theme = theme;
  document.documentElement.dataset.theme = theme;
  save(LS.theme, theme);
  const btn = document.getElementById('themeBtn');
  if (btn) btn.querySelector('use').setAttribute('href', theme === 'dark' ? '#i-moon' : '#i-sun');
}

export function toggleSidebar() {
  state.collapsed = !state.collapsed;
  document.querySelector('.app').classList.toggle('side-collapsed', state.collapsed);
  save(LS.sidebar, state.collapsed);
}

export function toggleGroup(name) {
  state.groups[name] = !state.groups[name];
  save(LS.groups, state.groups);
  applyGroups();
}

export function applyGroups() {
  document.querySelectorAll('.nav-group').forEach(g => {
    const name = g.dataset.group;
    const collapsed = !state.groups[name];
    g.classList.toggle('collapsed', collapsed);
    g.querySelector('.nav-group-head')?.setAttribute('aria-expanded', String(!collapsed));
  });
}
