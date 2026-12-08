// 主入口：初始化会话、加载数据、绑定交互
import { api, initSession, currentSession } from './api.js';
import { state, setTheme, toggleSidebar, toggleGroup, applyGroups } from './store.js';
import { ico, toast, openModal, closeModal, initConfirm, confirmAction } from './ui.js';
import {
  renderOverview, renderServices, renderLogs, renderPlugins, renderUsers,
  renderMatrix, renderAudit, renderLite, isLiteView, loadServices, loadPlugins, loadUsers,
} from './views.js';

const $ = id => document.getElementById(id);

const VIEW_NAMES = {
  overview: '资源概览', services: '服务管理', logs: '日志中心', plugins: '插件管理',
  docker: 'Docker 容器', cron: '定时任务', wol: 'WOL 唤醒', network: '网络信息',
  users: '用户管理', settings: '设置',
  files: '文件管理', backup: '备份 / 快照', localauth: '自有账号', fplugin: '自研插件包',
  proxy: '反向代理 / 证书', ssl: '建站 / SSL', hosts: '多主机', billing: '付费体系',
  linux: '通用 Linux', sysaccount: 'fnOS 系统账号',
};

async function loadLogs() {
  try {
    state.data.logs = await api.logs($('logSearch')?.value || '', state.logLevel);
    renderLogs(state.data.logs);
  } catch (e) { toast(e.message, 'error'); }
}

async function loadAll() {
  try {
    const [metrics, services, logs, plugins, users, matrix, audit] = await Promise.all([
      api.metrics(), api.services(), api.logs(), api.plugins(), api.users(), api.matrix(), api.audit(),
    ]);
    state.data = { metrics, services, logs, plugins, users, matrix, audit };
    renderOverview(metrics);
    renderServices(services);
    renderLogs(logs);
    renderPlugins(plugins);
    renderUsers(users);
    renderMatrix(matrix);
    renderAudit(audit);
    // 身份条
    const session = currentSession();
    const whoAva = document.querySelector('.identity-bar .ava');
    const who = document.querySelector('.identity-bar .who');
    if (whoAva && who && session) {
      whoAva.textContent = (session.user.name || 'U')[0].toUpperCase();
      const roleLabel = { admin: '管理员', operator: '运维员', viewer: '只读' }[session.user.role];
      who.innerHTML = `<b>${session.user.name} <span class="role-badge ${session.user.role}">${roleLabel}</span></b>
        <p>@${session.user.name} · fnOS UID ${session.user.uid} · Isadmin = ${session.user.is_admin}</p>`;
    }
  } catch (e) {
    toast(`数据加载失败：${e.message}`, 'error');
  }
}

function switchView(name) {
  state.view = name;
  const lite = isLiteView(name);
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === (lite ? 'view-lite' : `view-${name}`)));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.toggle('active', n.dataset.view === name));
  if ($('crumb')) $('crumb').textContent = VIEW_NAMES[name] || name;
  document.querySelectorAll('.nav-group').forEach(g => {
    g.classList.toggle('has-active', !!g.querySelector(`[data-view="${name}"]`));
  });
  // 切到某组时自动展开该组
  const group = document.querySelector(`.nav-group:has([data-view="${name}"])`);
  if (group && state.groups[group.dataset.group] === false) {
    state.groups[group.dataset.group] = true;
    try { localStorage.setItem('fnpanel-groups', JSON.stringify(state.groups)); } catch { /* noop */ }
    applyGroups();
  }
  document.querySelector('.sidebar')?.classList.remove('open');
  // 按需加载
  const loaders = {
    logs: loadLogs, users: loadUsers, plugins: loadPlugins, services: loadServices,
    overview: async () => { try { renderOverview(await api.metrics()); } catch { /* 已有数据 */ } },
  };
  if (lite) renderLite(name);
  else if (loaders[name]) loaders[name]();
}

function bindEvents() {
  document.querySelectorAll('.nav-item').forEach(n => n.addEventListener('click', () => switchView(n.dataset.view)));
  document.querySelectorAll('.nav-group-head').forEach(h => h.addEventListener('click', () => toggleGroup(h.parentElement.dataset.group)));

  $('collapseBtn')?.addEventListener('click', toggleSidebar);
  $('menuBtn')?.addEventListener('click', () => document.querySelector('.sidebar')?.classList.toggle('open'));
  $('themeBtn')?.addEventListener('click', () => setTheme(state.theme === 'dark' ? 'light' : 'dark'));
  $('notifBtn')?.addEventListener('click', () => toast('通知铃铛（原型交互）', 'info'));

  // 暴露给内联 onclick 使用（原型的关闭弹窗调用）
  window.closeModal = closeModal;
  window.toast = toast;
  window.openAudit = async () => {
    try { state.data.audit = await api.audit(); renderAudit(state.data.audit); openModal('auditModal'); }
    catch (e) { toast(e.message, 'error'); }
  };
  window.simulateDenied = async () => {
    try { await api.simulateDenied(); } catch (e) { toast(e.message, 'error'); }
  };
  window.simulateConflict = async () => {
    try {
      const r = await api.simulateConflict();
      toast(`双轨身份冲突：gateway=${r.gateway_role} / local=${r.local_role} → 应用较低权限 ${r.applied_role}，已写 auth_conflict`, 'error');
      await loadUsers();
    } catch (e) { toast(e.message, 'error'); }
  };
  window.openCap = () => openCapModal();
  window.addEventListener('fnpanel:navigate', e => switchView(e.detail));

  $('svcSearch')?.addEventListener('input', () => renderServices(state.data.services));
  $('svcFilter')?.addEventListener('click', e => {
    if (e.target.tagName !== 'BUTTON') return;
    state.svcFilter = e.target.dataset.f;
    $('svcFilter').querySelectorAll('button').forEach(b => b.classList.toggle('active', b === e.target));
    renderServices(state.data.services);
  });
  $('logSearch')?.addEventListener('input', loadLogs);
  $('logLevels')?.addEventListener('click', e => {
    if (e.target.tagName !== 'BUTTON') return;
    state.logLevel = e.target.dataset.l;
    $('logLevels').querySelectorAll('.chip').forEach(c => c.classList.toggle('active', c === e.target));
    loadLogs();
  });
  $('userScope')?.addEventListener('click', e => {
    if (e.target.tagName !== 'BUTTON') return;
    state.userScope = e.target.dataset.s;
    $('userScope').querySelectorAll('button').forEach(b => b.classList.toggle('active', b === e.target));
    renderUsers(state.data.users);
  });
  $('rangeSeg')?.addEventListener('click', e => {
    if (e.target.tagName !== 'BUTTON') return;
    $('rangeSeg').querySelectorAll('button').forEach(b => b.classList.toggle('active', b === e.target));
  });
}

function openCapModal() {
  const plugin = { name: 'Docker 容器管理', version: 'v1.4.2', source: 'official' };
  $('capOk').onclick = async () => {
    $('capOk').disabled = true;
    $('capOk').textContent = '安装中…';
    $('installProgress').style.width = '100%';
    try {
      await api.pluginInstall('docker', plugin.source, ['metrics.read', 'docker.manage']);
      toast('插件安装完成，已加入导航', 'success');
      await loadPlugins();
    } catch (e) { toast(e.message, 'error'); }
    closeModal('capModal');
    $('capOk').disabled = false;
    $('capOk').textContent = '确认并安装';
    $('installProgress').style.width = '0';
  };
  openModal('capModal');
}

function collectTokens() {
  const cs = getComputedStyle(document.documentElement);
  const names = ['--bg','--surface-1','--surface-2','--surface-3','--border','--border-strong','--border-soft',
    '--text-1','--text-2','--text-3','--primary','--primary-soft','--success','--success-soft','--warning',
    '--danger','--info','--font-body','--font-mono','--r-md','--r-sm'];
  const tokens = {};
  names.forEach(n => { tokens[n] = cs.getPropertyValue(n).trim(); });
  tokens['--theme'] = state.theme;
  return tokens;
}

function bindBridge() {
  // 通用微应用 bridge：从消息来源识别具体 iframe，多个微应用共用一套通信逻辑
  const reply = (source, msg) => source?.postMessage({ __fnpanel: true, ...msg }, '*');
  window.addEventListener('message', e => {
    const d = e.data;
    if (!d || !d.__fnpanel) return;
    const source = e.source;
    if (d.type === 'ready') {
      const tokens = collectTokens();
      // apiBase：把浏览器对相对路径的解析结果交给微应用，网关/本地模式通用
      const apiBase = new URL('api/', document.baseURI).pathname;
      reply(source, { type: 'theme', payload: tokens, apiBase });
      // iframe 可能尚未完成首次绘制，补发一次确保令牌落地
      setTimeout(() => reply(source, { type: 'theme', payload: tokens, apiBase }), 300);
    } else if (d.type === 'toast') {
      toast(d.payload.msg, d.payload.type);
    } else if (d.type === 'confirm') {
      confirmAction(d.payload.title, d.payload.desc, d.payload.note || '该操作来自独立微应用，经能力授权并写入审计。', () => {
        reply(source, { type: 'confirmResult', id: d.id, payload: { ok: true } });
      });
    }
  });
}

function startSSE() {
  try {
    const es = api.stream();
    es.addEventListener('metrics', e => {
      try {
        const data = JSON.parse(e.data);
        state.data.metrics = data;
        if (state.view === 'overview') renderOverview(data);
        const pill = document.querySelector('.live-pill');
        if (pill) pill.innerHTML = '<span class="live-dot"></span>SSE 实时连接';
      } catch { /* 忽略格式错误帧 */ }
    });
    es.onerror = () => {
      const pill = document.querySelector('.live-pill');
      if (pill) pill.innerHTML = '<span class="live-dot" style="background:var(--warning)"></span>重连中…';
    };
  } catch { /* SSE 不可用时静默降级为轮询 */ }
}

async function main() {
  initConfirm();
  setTheme(state.theme);
  if (state.collapsed) document.querySelector('.app')?.classList.add('side-collapsed');
  applyGroups();
  bindEvents();
  bindBridge();
  await initSession();
  await loadAll();
  switchView('overview');
  startSSE();
}

main().catch(e => toast(`启动失败：${e.message}`, 'error'));
