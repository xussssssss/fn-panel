// API 层：统一 fetch 封装，CSRF token 注入，错误归一化
// 所有 URL 使用相对路径（不带前导斜杠），由页面 <base> 决定前缀：
// 本地开发 base=/ ，网关模式 base=/app/fnpanel/ ，两种模式同一套代码。
let session = null;

export async function initSession() {
  const res = await fetch('api/session');
  if (!res.ok) throw new Error('无法获取会话');
  session = await res.json();
  return session;
}

export function currentSession() { return session; }
export function csrf() { return session?.user?.csrf || ''; }

async function request(url, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...options.headers };
  if (csrf()) headers['X-CSRF-Token'] = csrf();
  const res = await fetch(url, { ...options, headers, credentials: 'same-origin' });
  let data;
  try { data = await res.json(); } catch { data = {}; }
  if (!res.ok) {
    const err = new Error(data.error || `请求失败 ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

const post = (url, body = {}) => request(url, { method: 'POST', body: JSON.stringify(body) });

export const api = {
  metrics: () => request('api/metrics'),
  services: () => request('api/services'),
  serviceAction: (name, action) => post(`api/services/${name}/${action}`),
  logs: (q = '', level = 'ALL') => request(`api/logs?q=${encodeURIComponent(q)}&level=${level}`),
  plugins: () => request('api/plugins'),
  pluginToggle: (id, enabled) => post(`api/plugins/${id}/toggle`, { enabled }),
  pluginInstall: (id, source, capabilities) => post(`api/plugins/${id}/install`, { source, capabilities }),
  pluginImport: (manifest, signature) => post('api/plugins/import', { manifest, signature }),
  pluginUninstall: (id) => post(`api/plugins/${id}/uninstall`),
  users: () => request('api/users'),
  userRole: (uid, role) => post(`api/users/${uid}/role`, { role }),
  userToggle: (uid) => post(`api/users/${uid}/toggle`),
  localAccounts: () => request('api/local-accounts'),
  localAccountCreate: (data) => post('api/local-accounts', data),
  loginLocal: (username, password) => post('api/auth/login', { username, password }),
  logoutLocal: () => post('api/auth/logout'),
  matrix: () => request('api/permissions/matrix'),
  audit: () => request('api/audit'),
  simulateDenied: () => post('api/audit/simulate-denied'),
  simulateConflict: () => post('api/audit/simulate-conflict'),
  settings: () => request('api/settings'),
  saveSettings: (data) => post('api/settings', data),
  stream: () => new EventSource('api/stream'),

  // 运维工具：文件管理 / 备份
  files: (path) => request(`api/files?path=${encodeURIComponent(path)}`),
  fileRead: (path, offset = 0, limit = 65536) =>
    request(`api/files/read?path=${encodeURIComponent(path)}&offset=${offset}&limit=${limit}`),
  fileWrite: (path, data, append = false) => post('api/files/write', { path, data, append }),
  fileDelete: (path) => post('api/files/delete', { path }),
  backups: () => request('api/backups'),
  backupCreate: (data) => post('api/backups', data),
  backupToggle: (id, enabled) => post(`api/backups/${id}/toggle`, { enabled }),
  backupRun: (id) => post(`api/backups/${id}/run`),

  // 扩展能力 / 系统账号
  proxySites: () => request('api/proxy/sites'),
  proxyAdd: (data) => post('api/proxy/sites', data),
  proxyRenew: (id) => post(`api/proxy/sites/${id}/renew`),
  hosts: () => request('api/hosts'),
  hostAdd: (data) => post('api/hosts', data),
  hostRevoke: (id) => post(`api/hosts/${id}/revoke`),
  license: () => request('api/license'),
  licenseActivate: (code) => post('api/license', { code }),
  linuxInfo: () => request('api/linux'),
  sysaccount: () => request('api/sysaccount'),
  sysaccountOp: (data) => post('api/sysaccount', data),

  // P2 微应用通用契约：GET 读取资源，POST 执行动作
  microapp: (appId, resource, action = '') =>
    request(`api/microapp/${appId}/${resource}${action ? '/' + action : ''}`),
  microappAction: (appId, resource, action) => post(`api/microapp/${appId}/${resource}/${action}`),
};
