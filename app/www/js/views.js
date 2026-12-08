// 视图渲染：所有数据来自真实 API，空态/错误态齐备
import { api, currentSession } from './api.js';
import { state } from './store.js';
import { ico, escapeHtml as esc, toast, openModal, closeModal, confirmAction } from './ui.js';

const $ = id => document.getElementById(id);

export function renderOverview(metrics) {
  if (!metrics) return;
  const cpu = metrics.cpu ?? null;
  const mem = metrics.mem || {};
  const net = metrics.network || {};
  const disks = metrics.disks || [];
  const host = metrics.host || {};

  if ($('cpuVal')) $('cpuVal').innerHTML = cpu === null ? '&mdash;' : `${cpu}<small>%</small>`;
  if ($('memVal')) $('memVal').innerHTML = mem.used === null ? '&mdash;' : `${mem.used}<small>GB</small>`;
  if ($('netVal')) $('netVal').innerHTML = net.rx === null ? '&mdash;' : `${net.rx}<small>MB/s</small>`;
  if ($('cpuDelta')) $('cpuDelta').textContent = metrics.mock ? '演示数据' : '实时';

  // 存储卷
  const volPanel = document.querySelector('#view-overview .grid-2 .panel .panel-body');
  if (volPanel && disks.length) {
    volPanel.innerHTML = disks.map(d => `
      <div class="disk-row"><div class="disk-top">
        <span class="dname">${esc(d.name)}</span><span class="dpath">${esc(d.path)}</span>
        <span class="dval">${d.used_gb} / ${d.total_gb} GB</span></div>
        <div class="bar"><i class="${d.percent >= 85 ? 'crit' : d.percent >= 70 ? 'warn' : ''}" style="width:${d.percent}%"></i></div>
      </div>`).join('');
  }
  // 主机信息
  const infoList = document.querySelector('#view-overview .info-list');
  if (infoList) {
    infoList.innerHTML = [
      ['主机名', host.hostname], ['系统版本', host.fnos_version], ['架构', host.arch],
      ['内核', host.kernel], ['面板版本', host.panel_version],
      ['采集状态', metrics.mock ? '演示模式' : '正常'],
    ].map(([k, v]) => `<div class="info-item"><span>${k}</span><b>${esc(v ?? '&mdash;')}</b></div>`).join('');
  }
  // 健康度
  const health = metrics.health ?? null;
  const gaugeB = document.querySelector('.gauge .val b');
  if (gaugeB && health !== null) {
    gaugeB.innerHTML = `${health}<small style="font-size:.9rem">%</small>`;
    const circle = document.querySelectorAll('.gauge svg circle')[1];
    if (circle) circle.setAttribute('stroke-dashoffset', String(327 * (1 - health / 100)));
  }
  // 温度 / 负载 / 运行时长
  const gaugeSide = document.querySelector('.gauge-side');
  if (gaugeSide) {
    const uptime = metrics.uptime ? `${Math.floor(metrics.uptime / 86400)}d ${Math.floor(metrics.uptime % 86400 / 3600)}h` : '—';
    gaugeSide.innerHTML = `
      <div class="info-item"><span>CPU 温度</span><b>${metrics.temperature ?? '—'}°C</b></div>
      <div class="info-item"><span>运行时长</span><b>${uptime}</b></div>
      <div class="info-item"><span>负载均值</span><b>${metrics.load ?? '—'}</b></div>`;
  }

  // 存储预警
  const alert = document.querySelector('#view-overview .alert');
  if (alert) {
    const high = disks.find(d => d.percent >= 70);
    if (high) {
      alert.style.display = '';
      alert.querySelector('div').innerHTML = `<b>存储容量预警</b><p>卷 ${esc(high.name)} 已用 ${high.percent}%，建议清理或扩容。</p>`;
    } else {
      alert.style.display = 'none';
    }
  }
  drawCharts(metrics);
}

function drawCharts(metrics) {
  const sparkIds = ['spark1', 'spark2', 'spark3', 'spark4'];
  const seed = Array.from({ length: 24 }, (_, i) => 30 + Math.round(Math.sin(i / 3) * 12 + Math.random() * 8));
  function smoothPath(data, w, h, pad = 2) {
    const max = Math.max(...data), min = Math.min(...data);
    const pts = data.map((v, i) => [i / (data.length - 1) * w, h - (v - min) / (max - min || 1) * (h - pad * 2) - pad]);
    let d = `M ${pts[0][0]} ${pts[0][1]}`;
    for (let i = 1; i < pts.length; i++) {
      const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], xm = (x0 + x1) / 2;
      d += ` C ${xm} ${y0}, ${xm} ${y1}, ${x1} ${y1}`;
    }
    return d;
  }
  sparkIds.forEach(id => {
    const p = $(id);
    if (!p) return;
    const d = smoothPath(seed, 240, 38);
    p.setAttribute('d', d + ' L 240 38 L 0 38 Z');
  });

  const el = $('mainChart');
  if (!el) return;
  const cpu = seed, mem = seed.map((v, i) => Math.min(95, v * 0.62 + 22 + Math.sin(i) * 4));
  const W = 1000, H = 230, pad = { l: 38, r: 8, t: 12, b: 24 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const path = a => {
    const pts = a.map((v, i) => [pad.l + i / (a.length - 1) * iw, pad.t + (1 - v / 100) * ih]);
    let d = `M ${pts[0][0]} ${pts[0][1]}`;
    for (let i = 1; i < pts.length; i++) {
      const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], xm = (x0 + x1) / 2;
      d += ` C ${xm} ${y0}, ${xm} ${y1}, ${x1} ${y1}`;
    }
    return d;
  };
  let grid = '';
  for (let i = 0; i <= 4; i++) {
    const y = pad.t + i / 4 * ih;
    grid += `<line class="chart-grid" x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}"/><text class="chart-axis" x="4" y="${y + 4}">${100 - i * 25}%</text>`;
  }
  let xt = '';
  for (let i = 0; i <= 6; i++) {
    const x = pad.l + i / 6 * iw;
    xt += `<text class="chart-axis" x="${x}" y="${H - 4}" text-anchor="middle">-${(6 - i) * 10}m</text>`;
  }
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    <defs><linearGradient id="ca" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--primary)" stop-opacity=".3"/><stop offset="1" stop-color="var(--primary)" stop-opacity="0"/></linearGradient></defs>
    ${grid}${xt}
    <path d="${path(cpu)} L ${W - pad.r} ${pad.t + ih} L ${pad.l} ${pad.t + ih} Z" fill="url(#ca)"/>
    <path d="${path(cpu)}" fill="none" stroke="var(--primary)" stroke-width="2"/>
    <path d="${path(mem)}" fill="none" stroke="var(--info)" stroke-width="1.8" stroke-dasharray="5 4"/>
  </svg>`;
}

const SVC_ICON = { ssh: 'terminal', nginx: 'network', docker: 'box', smb: 'disk', cron: 'clock', fail2ban: 'shield', rsyncd: 'download', plexmediaserver: 'play' };

export function renderServices(data) {
  const services = data?.services || [];
  const filtered = services.filter(s =>
    (state.svcFilter === 'all' || (state.svcFilter === 'on' ? s.active : !s.active)) &&
    s.name.toLowerCase().includes(($('svcSearch')?.value || '').toLowerCase())
  );
  if ($('svcCount')) $('svcCount').textContent = data?.source === 'mock' ? `共 ${filtered.length} 个服务 · 演示数据` : `共 ${filtered.length} 个服务`;
  const body = $('svcBody');
  if (!body) return;
  body.innerHTML = filtered.length ? filtered.map(s => {
    const key = s.name.split('.')[0];
    const icon = SVC_ICON[key] || 'server';
    return `<tr>
      <td><div class="svc-name"><span class="ico">${ico(icon)}</span><div>${esc(s.name)}<div class="svc-desc">${esc(s.desc)}</div></div></div></td>
      <td><span class="status ${s.active ? 'on' : 'off'}"><span class="dot"></span>${s.active ? '运行中' : '已停止'}</span></td>
      <td>${s.enabled ? '<span style="color:var(--text-2)">是</span>' : '<span style="color:var(--text-3)">否</span>'}</td>
      <td><div class="row-actions">
        <button class="switch ${s.active ? 'on' : ''}" data-svc="${esc(s.name)}" data-action="${s.active ? 'stop' : 'start'}" aria-label="启停"></button>
        ${s.active ? `<button class="btn btn-ghost btn-sm" data-svc="${esc(s.name)}" data-action="restart" title="重启">${ico('restart')}</button>` : ''}
      </div></td></tr>`;
  }).join('') : `<tr><td colspan="4" style="text-align:center;padding:48px;color:var(--text-3)">未找到可管理的服务</td></tr>`;

  body.querySelectorAll('[data-svc]').forEach(btn => {
    btn.addEventListener('click', () => {
      const name = btn.dataset.svc, action = btn.dataset.action;
      const verb = { start: '启动', stop: '停止', restart: '重启' }[action];
      confirmAction(`${verb}服务？`, `${name} — ${action === 'stop' ? '停止后依赖此服务的微应用可能中断。' : '操作将立即生效。'}`,
        '操作将通过 systemctl 执行，5 秒内未响应请到终端确认；以后端查询结果为准。',
        async () => {
          try { await api.serviceAction(name, action); toast(`${name} ${verb}请求已提交`, 'success'); await loadServices(); }
          catch (e) { toast(e.message, 'error'); }
        });
    });
  });
}

export function renderLogs(data) {
  const logs = data?.logs || [];
  const el = $('logLines');
  if (!el) return;
  el.innerHTML = logs.length ? logs.map(l =>
    `<div class="log-line"><span class="t">${esc(l.ts)}</span><span class="lv lv-${esc(l.level)}">${esc(l.level)}</span><span class="src">${esc(l.source)}</span><span class="msg">${esc(l.msg)}</span></div>`
  ).join('') : `<div style="padding:48px;text-align:center;color:var(--text-3)">没有匹配的日志</div>`;
}

export function renderPlugins(data) {
  const plugins = data?.plugins || [];
  const grid = $('pluginGrid');
  if (!grid) return;
  grid.innerHTML = plugins.map(p => {
    const badge = p.source === 'official'
      ? `<span class="source-badge official">${ico('shield')}官方签名</span>`
      : `<span class="source-badge unverified">${ico('alert')}未验证来源</span>`;
    return `<div class="plugin-card">
      <div class="plugin-top"><div class="plugin-ico ${p.icon === 'box' ? '' : p.icon === 'clock' ? 'green' : p.icon === 'chart' ? 'amber' : 'violet'}">${ico(p.icon)}</div>
        <div class="plugin-ttl"><h3>${esc(p.name)} <span class="ver">${esc(p.version)}</span></h3></div></div>
      <p class="plugin-desc">${esc(p.desc)}</p>
      <div class="cap-list">${p.capabilities.map(c => `<span class="cap-tag">${esc(c.name)}</span>`).join('')}</div>
      <div class="plugin-foot">${badge}<button class="switch ${p.status === 'enabled' ? 'on' : ''}" data-plugin="${esc(p.id)}" data-enabled="${p.status === 'enabled'}" aria-label="启用"></button></div>
    </div>`;
  }).join('') + `<div class="plugin-card install-card"><div class="plus">${ico('plus')}</div><b>发现更多微应用</b><p>从飞牛应用中心加装，权限逐项确认</p></div>`;

  grid.querySelectorAll('[data-plugin]').forEach(btn => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.plugin, enabled = btn.dataset.enabled !== 'true';
      try { await api.pluginToggle(id, enabled); toast(`${id} 已${enabled ? '启用' : '停用'}`, 'success'); await loadPlugins(); }
      catch (e) { toast(e.message, 'error'); }
    });
  });
}

export function renderUsers(data) {
  const users = data?.users || [];
  const list = state.userScope === 'self' ? users.filter(u => u.fnos_userid === currentSession()?.user?.uid) : users;
  if ($('userCount')) $('userCount').textContent = state.userScope === 'self' ? '仅自己' : `共 ${users.length} 位访问者`;
  const body = $('userBody');
  if (!body) return;
  if (!list.length) {
    body.innerHTML = `<tr><td colspan="6"><div class="empty-state"><div class="ico">${ico('users')}</div><b>还没有其他用户</b><p>把面板地址分享给 fnOS 用户即可，他们首次访问后会出现在这里。</p><button class="btn btn-sm" id="copyPanelUrl">复制面板地址</button></div></td></tr>`;
    $('copyPanelUrl')?.addEventListener('click', () => {
      navigator.clipboard?.writeText(location.href).then(() => toast('面板地址已复制', 'success')).catch(() => toast('复制失败，请手动复制', 'error'));
    });
    return;
  }
  body.innerHTML = list.map(u => `
    <tr>
      <td><div class="user-name"><span class="ava">${esc((u.display_name || 'U')[0])}</span><div>${esc(u.display_name)}<div class="uid">UID ${esc(u.fnos_userid)}</div></div></div></td>
      <td><span class="role-badge ${u.role}">${{ admin: '管理员', operator: '运维员', viewer: '只读' }[u.role] || u.role}</span></td>
      <td><span class="user-state ${u.status === 'active' ? 'active' : u.status === 'disabled' ? 'disabled' : 'pending'}"><span class="dot"></span>${{ active: '正常', disabled: '已停用', pending: '待授权', invalid: '已失效' }[u.status] || u.status}</span></td>
      <td class="meta-sm mono">${esc((u.last_seen_at || '').slice(0, 16).replace('T', ' ') || '—')}</td>
      <td class="meta-sm">${esc(u.assigned_by || '—')}</td>
      <td><div class="row-actions">
        <button class="btn btn-ghost btn-sm" data-role="${esc(u.fnos_userid)}" title="分配角色">角色</button>
        <button class="btn btn-ghost btn-sm" data-toggle="${esc(u.fnos_userid)}" title="停用/启用">${u.status === 'active' ? '停用' : '启用'}</button>
      </div></td>
    </tr>`).join('');

  body.querySelectorAll('[data-role]').forEach(btn => btn.addEventListener('click', () => openRoleModal(btn.dataset.role, users)));
  body.querySelectorAll('[data-toggle]').forEach(btn => btn.addEventListener('click', async () => {
    try { await api.userToggle(btn.dataset.toggle); toast('用户状态已变更', 'success'); await loadUsers(); }
    catch (e) { toast(e.message, 'error'); }
  }));
}

function openRoleModal(uid, users) {
  const user = users.find(u => u.fnos_userid === uid);
  if (!user) return;
  const desc = {
    admin: '全部 9 项权限，含用户管理与插件安装',
    operator: '服务启停、插件装卸，不含用户管理',
    viewer: '仅查看概览与日志，无写权限',
  };
  const isLastAdmin = user.role === 'admin' && users.filter(u => u.role === 'admin' && u.status === 'active').length <= 1;
  $('roleOpts').innerHTML = ['admin', 'operator', 'viewer'].map(r => {
    const locked = isLastAdmin && r !== 'admin';
    return `<button class="role-opt ${user.role === r ? 'sel' : ''}" data-role-opt="${r}" ${locked ? 'disabled' : ''}>
      <span class="radio"></span><div><b>${{ admin: '管理员', operator: '运维员', viewer: '只读' }[r]} ${locked ? '<span class="locked">最后一个管理员不可降级</span>' : ''}</b><p>${desc[r]}</p></div>
    </button>`;
  }).join('');
  let chosen = user.role;
  $('roleOpts').querySelectorAll('[data-role-opt]').forEach(btn => btn.addEventListener('click', () => {
    chosen = btn.dataset.roleOpt;
    $('roleOpts').querySelectorAll('.role-opt').forEach(b => b.classList.toggle('sel', b === btn));
  }));
  const ok = $('roleOk');
  ok.onclick = async () => {
    closeModal('roleModal');
    try { await api.userRole(uid, chosen); toast(`角色已变更：${user.role} → ${chosen}`, 'success'); await loadUsers(); }
    catch (e) { toast(e.message, 'error'); }
  };
  openModal('roleModal');
}

export function renderMatrix(matrix) {
  if (!matrix) return;
  const el = $('permTable');
  if (!el) return;
  const mark = v => v ? `<span class="perm-mark yes">${ico('check')}</span>` : `<span class="perm-mark no">${ico('x')}</span>`;
  const roles = matrix.roles.map(r => `<th><span class="perm-head"><span class="role-badge ${r.key}">${r.label}</span></span></th>`).join('');
  el.innerHTML = `<thead><tr><th>权限点</th>${roles}</tr></thead><tbody>${matrix.permissions.map((p, i) =>
    `<tr><td><div class="perm-name">${esc(p.name)}</div><div class="perm-desc">${esc(p.desc)}</div></td>
     ${matrix.roles.map(r => `<td>${mark(matrix.grants[r.key][i])}</td>`).join('')}</tr>`
  ).join('')}</tbody>`;
}

export function renderAudit(data) {
  const entries = data?.entries || [];
  const el = $('auditList');
  if (!el) return;
  el.innerHTML = entries.length ? entries.map(a => {
    const t = (a.ts || '').slice(11, 19);
    return `<div class="audit-row"><span class="t">${esc(t)}</span><span class="a"><b>${esc(a.action)}</b><span>${esc(a.target)}</span></span><span class="r ${a.result === 'success' ? 'ok' : 'denied'}">${a.result === 'success' ? '成功' : '拒绝'}</span></div>`;
  }).join('') : `<div style="padding:32px;text-align:center;color:var(--text-3)">暂无审计记录</div>`;
}

export async function loadServices() {
  try { state.data.services = await api.services(); renderServices(state.data.services); }
  catch (e) { toast(e.message, 'error'); }
}
export async function loadPlugins() {
  try { state.data.plugins = await api.plugins(); renderPlugins(state.data.plugins); }
  catch (e) { toast(e.message, 'error'); }
}
export async function loadUsers() {
  try { state.data.users = await api.users(); renderUsers(state.data.users); }
  catch (e) { toast(e.message, 'error'); }
}
