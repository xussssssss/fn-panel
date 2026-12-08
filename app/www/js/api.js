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
  const res = await fetch(url, { ...options, headers });
  let data;
  try { data = await res.json(); } catch { data = {}; }
  if (!res.ok) {
    const err = new Error(data.error || `请求失败 ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export const api = {
  metrics: () => request('api/metrics'),
  services: () => request('api/services'),
  serviceAction: (name, action) => request(`api/services/${name}/${action}`, { method: 'POST', body: '{}' }),
  logs: (q = '', level = 'ALL') => request(`api/logs?q=${encodeURIComponent(q)}&level=${level}`),
  plugins: () => request('api/plugins'),
  pluginToggle: (id, enabled) => request(`api/plugins/${id}/toggle`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  pluginInstall: (id, source, capabilities) => request(`api/plugins/${id}/install`, { method: 'POST', body: JSON.stringify({ source, capabilities }) }),
  pluginUninstall: (id) => request(`api/plugins/${id}/uninstall`, { method: 'POST', body: '{}' }),
  users: () => request('api/users'),
  userRole: (uid, role) => request(`api/users/${uid}/role`, { method: 'POST', body: JSON.stringify({ role }) }),
  userToggle: (uid) => request(`api/users/${uid}/toggle`, { method: 'POST', body: '{}' }),
  matrix: () => request('api/permissions/matrix'),
  audit: () => request('api/audit'),
  simulateDenied: () => request('api/audit/simulate-denied', { method: 'POST', body: '{}' }),
  settings: () => request('api/settings'),
  saveSettings: (data) => request('api/settings', { method: 'POST', body: JSON.stringify(data) }),
  stream: () => new EventSource('api/stream'),
  // P2 微应用通用契约：GET 读取资源，POST 执行动作
  microapp: (appId, resource, action = '') =>
    request(`api/microapp/${appId}/${resource}${action ? '/' + action : ''}`),
  microappAction: (appId, resource, action) =>
    request(`api/microapp/${appId}/${resource}/${action}`, { method: 'POST', body: '{}' }),
};
