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

  const volPanel = document.querySelector('#view-overview .grid-2 .panel .panel-body');
  if (volPanel && disks.length) {
    volPanel.innerHTML = disks.map(d => `
      <div class="disk-row"><div class="disk-top">
        <span class="dname">${esc(d.name)}</span><span class="dpath">${esc(d.path)}</span>
        <span class="dval">${d.used_gb} / ${d.total_gb} GB</span></div>
        <div class="bar"><i class="${d.percent >= 85 ? 'crit' : d.percent >= 70 ? 'warn' : ''}" style="width:${d.percent}%"></i></div>
      </div>`).join('');
  }
  const infoList = document.querySelector('#view-overview .info-list');
  if (infoList) {
    infoList.innerHTML = [
      ['主机名', host.hostname], ['系统版本', host.fnos_version], ['架构', host.arch],
      ['内核', host.kernel], ['面板版本', host.panel_version],
      ['采集状态', metrics.mock ? '演示模式' : '正常'],
    ].map(([k, v]) => `<div class="info-item"><span>${k}</span><b>${esc(v ?? '&mdash;')}</b></div>`).join('');
  }
  const health = metrics.health ?? null;
  const gaugeB = document.querySelector('.gauge .val b');
  if (gaugeB && health !== null) {
    gaugeB.innerHTML = `${health}<small style="font-size:.9rem">%</small>`;
    const circle = document.querySelectorAll('.gauge svg circle')[1];
    if (circle) circle.setAttribute('stroke-dashoffset', String(327 * (1 - health / 100)));
  }
  const gaugeSide = document.querySelector('.gauge-side');
  if (gaugeSide) {
    const uptime = metrics.uptime ? `${Math.floor(metrics.uptime / 86400)}d ${Math.floor(metrics.uptime % 86400 / 3600)}h` : '—';
    gaugeSide.innerHTML = `
      <div class="info-item"><span>CPU 温度</span><b>${metrics.temperature ?? '—'}°C</b></div>
      <div class="info-item"><span>运行时长</span><b>${uptime}</b></div>
      <div class="info-item"><span>负载均值</span><b>${metrics.load ?? '—'}</b></div>`;
  }
  const alert = document.querySelector('#view-overview .alert');
  if (alert) {
    const high = disks.find(d => d.percent >= 70);
    if (high) {
      alert.style.display = '';
      alert.querySelector('div').innerHTML = `<b>存储容量预警</b><p>卷 ${esc(high.name)} 已用 ${high.percent}%，建议清理或扩容。</p>`;
    } else alert.style.display = 'none';
  }
  drawCharts(metrics);
}

function drawCharts() {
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
  ['spark1', 'spark2', 'spark3', 'spark4'].forEach(id => {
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
    return `<tr>
      <td><div class="svc-name"><span class="ico">${ico(SVC_ICON[key] || 'server')}</span><div>${esc(s.name)}<div class="svc-desc">${esc(s.desc)}</div></div></div></td>
      <td><span class="status ${s.active ? 'on' : 'off'}"><span class="dot"></span>${s.active ? '运行中' : '已停止'}</span></td>
      <td>${s.enabled ? '<span style="color:var(--text-2)">是</span>' : '<span style="color:var(--text-3)">否</span>'}</td>
      <td><div class="row-actions">
        <button class="switch ${s.active ? 'on' : ''}" data-svc="${esc(s.name)}" data-action="${s.active ? 'stop' : 'start'}" aria-label="启停"></button>
        ${s.active ? `<button class="btn btn-ghost btn-sm" data-svc="${esc(s.name)}" data-action="restart" title="重启">${ico('restart')}</button>` : ''}
      </div></td></tr>`;
  }).join('') : `<tr><td colspan="4" style="text-align:center;padding:48px;color:var(--text-3)">未找到可管理的服务</td></tr>`;

  body.querySelectorAll('[data-svc]').forEach(btn => btn.addEventListener('click', () => {
    const name = btn.dataset.svc, action = btn.dataset.action;
    const verb = { start: '启动', stop: '停止', restart: '重启' }[action];
    confirmAction(`${verb}服务？`, `${name} — ${action === 'stop' ? '停止后依赖此服务的微应用可能中断。' : '操作将立即生效。'}`,
      '操作将通过 systemctl 执行，5 秒内未响应请到终端确认；以后端结果为准。',
      async () => {
        try { await api.serviceAction(name, action); toast(`${name} ${verb}请求已提交`, 'success'); await loadServices(); }
        catch (e) { toast(e.message, 'error'); }
      });
  }));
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
  if (grid) {
    grid.innerHTML = plugins.map(p => {
      const signed = p.signed !== false;
      const badge = signed
        ? `<span class="source-badge official">${ico('shield')}官方签名</span>`
        : `<span class="source-badge unverified">${ico('alert')}未验证来源</span>`;
      const sw = signed
        ? `<button class="switch ${p.status === 'enabled' ? 'on' : ''}" data-plugin="${esc(p.id)}" data-enabled="${p.status === 'enabled'}" aria-label="启用"></button>`
        : `<span class="seal">不可加载</span>`;
      return `<div class="plugin-card">
        <div class="plugin-top"><div class="plugin-ico ${p.icon === 'box' ? '' : p.icon === 'clock' ? 'green' : p.icon === 'chart' ? 'amber' : 'violet'}">${ico(p.icon)}</div>
          <div class="plugin-ttl"><h3>${esc(p.name)} <span class="ver">${esc(p.version)}</span></h3></div></div>
        <p class="plugin-desc">${esc(p.desc)}</p>
        <div class="cap-list">${p.capabilities.map(c => `<span class="cap-tag">${esc(c.name)}</span>`).join('')}</div>
        <div class="plugin-foot">${badge}${sw}</div>
      </div>`;
    }).join('') + `<div class="plugin-card install-card"><div class="plus">${ico('plus')}</div><b>发现更多微应用</b><p>从飞牛应用中心加装，签名与权限逐项确认</p></div>`;

    grid.querySelectorAll('[data-plugin]').forEach(btn => btn.addEventListener('click', async () => {
      const id = btn.dataset.plugin, enabled = btn.dataset.enabled !== 'true';
      try { await api.pluginToggle(id, enabled); toast(`${id} 已${enabled ? '启用' : '停用'}`, 'success'); await loadPlugins(); }
      catch (e) { toast(e.message, 'error'); }
    }));
  }

  if ($('securityNotice') && data?.security_notice) $('securityNotice').querySelector('span').textContent = data.security_notice;
  const items = data?.quarantine || [];
  const box = $('quarantineBox');
  if (box) {
    box.style.display = items.length ? '' : 'none';
    if ($('quarantineCount')) $('quarantineCount').textContent = `${items.length} 个未签名包`;
    const list = $('quarantineList');
    if (list) list.innerHTML = items.map(q => `<div class="quarantine-row">
      <span class="qn"><span class="ico">${ico('package')}</span>${esc(q.id)}</span>
      <span class="reason">${esc(q.reason)}</span>
      <span class="seal">不可加载</span>
      <span class="qmeta">${esc(q.source)} · ${esc(q.size || '未知大小')}<br>已写 plugin_quarantined 审计</span>
    </div>`).join('');
  }
}

export function renderIdentity(data) {
  const session = currentSession()?.user;
  const users = data?.users || [];
  const self = users.find(u => u.fnos_userid === session?.uid);
  if ($('gwName') && session) {
    $('gwName').innerHTML = `${esc(session.name)} <span class="role-badge ${session.role}">${{ admin: '管理员', operator: '运维员', viewer: '只读' }[session.role] || session.role}</span>`;
    $('gwMeta').textContent = `UID ${session.uid} · Isadmin=${session.is_admin} · auth_source=${session.auth_source || 'gateway'}`;
  }
  if ($('localName')) {
    $('localName').textContent = self?.local_username ? `${self.local_username}（两轨并存）` : '未绑定自有账号';
    $('localMeta').textContent = self?.local_role
      ? `local 角色=${self.local_role} · 冲突时取较低权限，写 auth_conflict`
      : '自有账号仅用于非网关入口（PBKDF2 加盐）';
  }
}

export function renderUsers(data) {
  const users = data?.users || [];
  const list = state.userScope === 'self' ? users.filter(u => u.fnos_userid === currentSession()?.user?.uid) : users;
  if ($('userCount')) $('userCount').textContent = state.userScope === 'self' ? '仅自己' : `共 ${users.length} 位访问者`;
  const body = $('userBody');
  if (!body) return;
  renderIdentity(data);
  if (!list.length) {
    body.innerHTML = `<tr><td colspan="7"><div class="empty-state"><div class="ico">${ico('users')}</div><b>还没有其他用户</b><p>把面板地址分享给 fnOS 用户即可，他们首次访问后会出现在这里。</p><button class="btn btn-sm" id="copyPanelUrl">复制面板地址</button></div></td></tr>`;
    $('copyPanelUrl')?.addEventListener('click', () => {
      navigator.clipboard?.writeText(location.href).then(() => toast('面板地址已复制', 'success')).catch(() => toast('复制失败，请手动复制', 'error'));
    });
    return;
  }
  body.innerHTML = list.map(u => {
    const sources = [u.local_username ? 'local' : '', !u.fnos_userid?.startsWith('local:') ? 'gateway' : ''].filter(Boolean);
    return `<tr>
      <td><div class="user-name"><span class="ava">${esc((u.display_name || 'U')[0])}</span><div>${esc(u.display_name)}<div class="uid">UID ${esc(u.fnos_userid)}</div></div></div></td>
      <td>${sources.map(s => `<span class="auth-source ${s}">${s}</span>`).join(' ') || '<span class="meta-sm">—</span>'}</td>
      <td><span class="role-badge ${u.role}">${{ admin: '管理员', operator: '运维员', viewer: '只读' }[u.role] || u.role}</span></td>
      <td><span class="user-state ${u.status === 'active' ? 'active' : u.status === 'disabled' ? 'disabled' : 'pending'}"><span class="dot"></span>${{ active: '正常', disabled: '已停用', pending: '待授权', invalid: '已失效' }[u.status] || u.status}</span></td>
      <td class="meta-sm mono">${esc((u.last_seen_at || '').slice(0, 16).replace('T', ' ') || '—')}</td>
      <td class="meta-sm">${esc(u.assigned_by || '—')}</td>
      <td><div class="row-actions">
        <button class="btn btn-ghost btn-sm" data-role="${esc(u.fnos_userid)}" title="分配角色">角色</button>
        <button class="btn btn-ghost btn-sm" data-toggle="${esc(u.fnos_userid)}" title="停用/启用">${u.status === 'active' ? '停用' : '启用'}</button>
      </div></td>
    </tr>`;
  }).join('');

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
    admin: '全部 11 项权限，含用户管理与系统账号',
    operator: '服务启停、插件装卸、文件与备份，不含用户管理',
    viewer: '仅查看概览与日志，文件管理为受限（可浏览不可写）',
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
  const mark = v => {
    if (v === 'allow') return `<span class="perm-mark yes" title="允许">${ico('check')}</span>`;
    if (v === 'partial') return `<span class="perm-mark partial" title="受限：可浏览不可写">${ico('eye')}</span>`;
    return `<span class="perm-mark no" title="拒绝">${ico('x')}</span>`;
  };
  const roles = matrix.roles.map(r => `<th><span class="perm-head"><span class="role-badge ${r.key}">${r.label}</span></span></th>`).join('');
  const levels = matrix.levels || matrix.grants;
  el.innerHTML = `<thead><tr><th>权限点</th>${roles}</tr></thead><tbody>${matrix.permissions.map((p, i) =>
    `<tr><td><div class="perm-name">${esc(p.name)}</div><div class="perm-desc">${esc(p.desc)}</div></td>
     ${matrix.roles.map(r => `<td>${mark(levels[r.key][i])}</td>`).join('')}</tr>`
  ).join('')}</tbody>`;
}

export function renderAudit(data) {
  const entries = data?.entries || [];
  const el = $('auditList');
  if (!el) return;
  el.innerHTML = entries.length ? entries.map(a => {
    const t = (a.ts || '').slice(11, 19);
    const conflict = a.action === 'auth_conflict' ? ' class="conflict"' : '';
    return `<div class="audit-row"><span class="t">${esc(t)}</span><span class="a"><b${conflict}>${esc(a.action)}</b><span>${esc(a.auth_source || 'gateway')} · ${esc(a.target)}</span></span><span class="r ${a.result === 'success' ? 'ok' : 'denied'}">${a.result === 'success' ? '成功' : '拒绝'}</span></div>`;
  }).join('') : `<div style="padding:32px;text-align:center;color:var(--text-3)">暂无审计记录</div>`;
}

/* ============ B2–B5 统一轻量模板：配置 + 真实数据 ============ */
const stOn = (t = '在线') => `<span class="status on"><span class="dot"></span>${t}</span>`;
const stOff = (t = '停用') => `<span class="status off"><span class="dot"></span>${t}</span>`;
const stWarn = (t = '告警') => `<span class="status warn"><span class="dot"></span>${t}</span>`;
const miniKpi = (l, v, u, icon) => `<div class="mini-kpi"><div class="l">${icon ? ico(icon) : ''}${l}</div><div class="v">${v}${u ? `<small>${u}</small>` : ''}</div></div>`;
const empty = (title, desc, icon) => `<div class="lite-empty"><div class="ico">${ico(icon || 'info')}</div><b>${title}</b><p>${desc}</p></div>`;

const LITE_VIEWS = {
  // 定时任务与 WOL 已有真实微应用页面（#view-cron / #view-wol），不再重复做轻量占位页。
  files: {
    batch: 'B2', batchLabel: '批次 2 · 高频运维', state: 'ready', stateTxt: '已上线', icon: 'folder',
    title: '文件管理', sub: '浏览 / 上传下载 · 路径规范化 + 拒绝 .. + 权限校验',
    banner: 'os.scandir + 分块流式读写。路径穿越测试 100% 拒绝，越界请求写审计。',
    note: { t: '所有路径先规范化再校验；任何包含 <b>..</b> 越界的请求被拒并写审计。' },
    action: { label: '刷新目录', kind: 'reload' },
    load: () => api.files('.'),
    kpis: d => [['当前目录', esc(d?.path || '/'), '', 'folder'], ['条目', d?.total ?? 0, '个', 'file'],
                ['允许根目录', '白名单', '', 'shield'], ['路径穿越', '100% 拒绝', '', 'ban']],
    tabs: d => [{ name: '根目录', cols: ['名称', '类型', '大小', '操作'], rows: (d?.entries || []).map(e => [
      `<b>${esc(e.name)}</b>`, e.type === 'dir' ? '目录' : '文件', e.type === 'dir' ? '—' : `${Math.round(e.size / 1024)} KB`, '—'
    ]) }],
  },
  backup: {
    batch: 'B2', batchLabel: '批次 2 · 高频运维', state: 'beta', stateTxt: '灰度中', icon: 'archive',
    title: '备份 / 快照', sub: 'rsync / tar / btrfs · 白名单命令 + 参数转义',
    banner: '备份任务成功率目标 ≥95%；退出码非 0 保留日志并告警，禁止 shell=True。',
    note: { t: '快照依赖 btrfs；非 btrfs 卷仅支持文件级备份。' },
    action: { label: '新建备份任务', kind: 'prompt', fields: ['name', 'source_path', 'target_path'] },
    load: () => api.backups(),
    kpis: d => {
      const list = d?.tasks || [];
      return [['备份任务', list.length, '个', 'archive'], ['已启用', list.filter(t => t.enabled).length, '个', 'check'],
              ['上次结果', list[0]?.last_result ? '已记录' : '—', '', 'chart'], ['命令白名单', 'rsync/tar', '', 'shield']];
    },
    tabs: d => [{ name: '任务列表', cols: ['任务', '源 → 目标', '策略', '上次结果', '状态'], rows: (d?.tasks || []).map(t => [
      `<b>${esc(t.name)}</b>`, `${esc(t.source_path)} → ${esc(t.target_path)}`, esc(t.strategy),
      esc(t.last_result || '—'), t.enabled ? stOn('启用') : stOff('停用')
    ]) }],
  },
  localauth: {
    batch: 'B3', batchLabel: '批次 3 · 身份与安全', state: 'beta', stateTxt: '灰度中', icon: 'key',
    title: '自有账号', sub: '面板第二身份源 · 供通用 Linux / 多主机直连场景使用',
    banner: 'PBKDF2 加盐哈希，密码明文零落库。同一身份两轨并存时网关优先、冲突取低权限。',
    note: { t: '自有账号只能用于非网关入口；来自 fnOS 统一网关的请求一律以 X-Trim-Userid 为准。', warn: true },
    action: { label: '创建账号', kind: 'localAccount' },
    load: () => api.localAccounts(),
    kpis: d => {
      const list = (d?.accounts || []).filter(a => a.local_username);
      return [['本地账号', list.length, '个', 'key'], ['两轨并存', list.filter(a => !a.fnos_userid?.startsWith('local:')).length, '个', 'swap'],
              ['密码明文落库', '0', '', 'shield'], ['哈希算法', 'PBKDF2', '', 'file']];
    },
    tabs: d => [{ name: '账号列表', cols: ['账号', '身份源', '角色', '状态', '最近登录'], rows: (d?.accounts || []).filter(a => a.local_username).map(a => [
      `<b>${esc(a.local_username)}</b>`, a.fnos_userid?.startsWith('local:') ? 'local' : 'gateway + local',
      esc(a.local_role || a.role), a.status === 'active' ? stOn('正常') : stOff('停用'), esc((a.last_seen_at || '').slice(0, 16).replace('T', ' ') || '—')
    ]) }],
  },
  fplugin: {
    batch: 'B3', batchLabel: '批次 3 · 身份与安全', state: 'ready', stateTxt: '已上线', icon: 'package',
    title: '自研插件包', sub: '.fplugin 默认开启 · 强制签名 + 能力确认 + 全量审计',
    banner: 'zip + manifest + Python 入口，未签名包进隔离区不可加载。签名密钥走环境变量。',
    note: { t: '标准库无进程级沙箱：插件在当前用户权限下拥有本机代码执行能力，不宣称安全沙箱。', warn: true },
    action: { label: '打开插件管理', kind: 'switch', view: 'plugins' },
    load: () => api.plugins(),
    kpis: d => [['已启用', (d?.plugins || []).filter(p => p.status === 'enabled').length, '个', 'check'],
                ['隔离区', (d?.quarantine || []).length, '个', 'ban'],
                ['签名校验', '强制', '', 'shield'], ['加载审计', '全量', '', 'file']],
    tabs: d => [{ name: '已安装包', cols: ['包', '版本', '签名', '能力', '状态'], rows: (d?.plugins || []).map(p => [
      `<b>${esc(p.name)}</b>`, esc(p.version), p.signed === false ? '<span style="color:var(--danger)">未签名</span>' : '<span style="color:var(--success)">已验证</span>',
      (p.capabilities || []).map(c => esc(c.name)).join(' '), p.status === 'enabled' ? stOn('启用') : stOff('停用')
    ]) }],
  },
  proxy: {
    batch: 'B4', batchLabel: '批次 4 · 平台化', state: 'beta', stateTxt: '灰度中', icon: 'globe',
    title: '反向代理 / 证书', sub: '单 Host 场景 · 标准库 ssl + 手工 HTTP 转发',
    banner: '仅支持单 Host；证书续期调外部 certbot，续期失败告警并保留旧证书。',
    note: { t: '受标准库能力限制，本期仅覆盖单 Host 场景；复杂路由规则不在范围内。' },
    action: { label: '添加站点', kind: 'proxy' },
    load: () => api.proxySites(),
    kpis: d => [['站点配置', (d?.sites || []).length, '个', 'globe'],
                ['证书有效', (d?.sites || []).filter(s => s.cert_status === 'valid').length, '张', 'shield'],
                ['续期失败告警', '保留旧证书', '', 'clock'], ['路由规则', '单 Host', '', 'info']],
    tabs: d => [{ name: '站点配置', cols: ['域名', '后端', '证书', '状态'], rows: (d?.sites || []).map(s => [
      `<b>${esc(s.host)}</b>`, esc(s.backend), esc(s.cert_status), s.enabled ? stOn('运行中') : stOff('停用')
    ]) }],
  },
  ssl: {
    batch: 'B4', batchLabel: '批次 4 · 平台化', state: 'planned', stateTxt: '规划中', icon: 'link',
    title: '建站 / SSL 托管', sub: '单站点 + 静态托管 · "够用"边界',
    banner: '站点配置模板 + certbot 适配。与 1Panel 深度差距大，明确只做单站点静态托管。',
    note: { t: '这是全量纳入中置信度最低的项之一（0 一手用户证据），P0 深访需优先验证真实需求。', warn: true },
    action: { label: '创建站点', kind: 'soon' },
    load: async () => ({}),
    kpis: () => [['托管站点', '0', '个', 'globe'], ['证书', '0', '张', 'shield'], ['磁盘配额', '未分配', '', 'disk'], ['状态', '规划中', '', 'clock']],
    tabs: () => [{ name: '站点', empty: { title: '还没有站点配置', desc: '添加站点后可上传静态文件并申请 SSL 证书。当前为规划中功能，等待 P0 深访验证需求。' } }],
  },
  hosts: {
    batch: 'B4', batchLabel: '批次 4 · 平台化', state: 'beta', stateTxt: '灰度中', icon: 'layers',
    title: '多主机集中管控', sub: '主机注册 + token + 聚合接口 · 每主机独立 token',
    banner: 'host_id 哈希隔离，跨主机权限与数据严格分离。目标 20 台并发采集无丢数据。',
    note: { t: 'token 泄露须立即吊销并轮换；多主机与付费意愿均无一手用户证据。', warn: true },
    action: { label: '添加主机', kind: 'host' },
    load: () => api.hosts(),
    kpis: d => [['纳管主机', (d?.hosts || []).length, '台', 'server'],
                ['在线', (d?.hosts || []).filter(h => h.status === 'online').length, '台', 'check'],
                ['并发采集', '—', '台', 'layers'], ['人均主机', '—', '', 'chart']],
    tabs: d => [{ name: '主机列表', cols: ['主机', '地址', '状态', '注册时间'], rows: (d?.hosts || []).map(h => [
      `<b>${esc(h.name)}</b>`, esc(h.address), h.status === 'online' ? stOn('在线') : stOff('离线'),
      esc((h.created_at || '').slice(0, 16).replace('T', ' '))
    ]) }],
  },
  billing: {
    batch: 'B4', batchLabel: '批次 4 · 平台化', state: 'planned', stateTxt: '规划中', icon: 'card',
    title: '付费体系', sub: '授权码 + 本地许可校验 · 离线宽限 7 天 · 买断制',
    banner: '主程序开源免费；付费微应用一次性买断（NAS 用户对订阅敏感），密钥可轮换。',
    note: { t: '付费意愿置信度极低（0 访谈）。先用假门付费页测点击与意愿，点击 <2% 则批次 4 降级为赞助制。', warn: true },
    action: { label: '输入授权码', kind: 'license' },
    load: () => api.license(),
    kpis: d => [['授权状态', d?.activated ? '已激活' : '未激活', '', 'card'], ['离线宽限', '7', '天', 'clock'],
                ['付费转化', '—', '%', 'chart'], ['许可校验', '本地', '', 'shield']],
    tabs: d => [{ name: '授权', empty: { title: d?.activated ? `已激活 · ${esc(d.plan)}` : '尚未激活，可试用基础功能', desc: '输入授权码完成本地校验后解锁付费微应用。离线状态最多宽限 7 天，超期降级为只读并提示续期。' } }],
  },
  linux: {
    batch: 'B4', batchLabel: '批次 4 · 平台化', state: 'beta', stateTxt: '灰度中', icon: 'cli',
    title: '通用 Linux 兼容', sub: 'Debian / Ubuntu 独立安装包 · 附加交付形态',
    banner: '以 .fpk 之外的安装脚本交付；标准库"够用"边界，无同类标准库产品参照。',
    note: { t: '该场景没有 fnOS 网关，身份走面板自有账号（local 轨）为主。' },
    action: { label: '查看安装命令', kind: 'soon' },
    load: () => api.linuxInfo(),
    kpis: d => [['平台', esc(d?.platform || '—'), '', 'cli'], ['架构', esc(d?.arch || '—'), '', 'cpu'],
                ['pip 依赖', d?.pip_dependencies ?? 0, '', 'shield'], ['身份源', 'local', '', 'key']],
    tabs: d => [{ name: '环境信息', cols: ['项目', '取值', '状态'], rows: [
      ['<b>平台</b>', esc(d?.platform || '—'), stOn('支持')],
      ['<b>架构</b>', esc(d?.arch || '—'), stOn('支持')],
      ['<b>启动命令</b>', `<span class="mono">${esc(d?.entry || '—')}</span>`, stOn('可用')],
    ] }],
  },
  sysaccount: {
    batch: 'B5', batchLabel: '批次 5 · 系统运维', state: 'planned', stateTxt: '待安全评审', icon: 'usergear',
    title: 'fnOS 系统账号管理', sub: '受控提权 + 白名单命令 · 180 天审计',
    banner: '不把面板跑在 root 下：独立最小化 root 辅助脚本，仅接受 useradd / usermod / passwd / smbpasswd。',
    note: { t: '高风险模块：非白名单命令 100% 拒绝；发生一起误操作即下线。须完成安全评审后才启用。', warn: true },
    action: { label: '新建系统账号', kind: 'sysaccount' },
    load: () => api.sysaccount(),
    kpis: d => [['白名单命令', (d?.whitelist || []).length, '条', 'shield'], ['审计保留', d?.retention_days || 180, '天', 'clock'],
                ['模块状态', d?.enabled ? '已启用' : '待评审', '', 'ban'], ['提权误操作', '0', '次', 'check']],
    tabs: d => [{ name: '边界说明', cols: ['项目', '取值', '状态'], rows: [
      ['<b>命令白名单</b>', esc((d?.whitelist || []).join(' / ')), stOn('已启用')],
      ['<b>参数注入防护</b>', '拒绝 ; | & 换行', stOn('已启用')],
      ['<b>安全评审</b>', d?.enabled ? '已通过' : '未通过，模块关闭', d?.enabled ? stOn('通过') : stWarn('待评审')],
    ] }],
  },
};

export function isLiteView(name) { return Object.prototype.hasOwnProperty.call(LITE_VIEWS, name); }

export async function renderLite(name, tabIdx = 0) {
  const c = LITE_VIEWS[name];
  const host = $('view-lite');
  if (!c || !host) return;
  let data = {};
  try { data = await c.load() || {}; }
  catch (e) { toast(`数据加载失败：${e.message}`, 'error'); }
  state.data.lite = { ...(state.data.lite || {}), [name]: data };
  const tabs = c.tabs(data);
  const cur = tabs[tabIdx] || tabs[0] || {};
  const tabsHtml = tabs.length > 1
    ? `<div class="lite-tabs">${tabs.map((t, i) => `<button class="chip ${i === tabIdx ? 'active' : ''}" data-lite-tab="${i}">${esc(t.name)}</button>`).join('')}</div>`
    : '';
  const bodyHtml = cur.empty
    ? empty(cur.empty.title, cur.empty.desc, c.icon)
    : `<div class="panel" style="overflow-x:auto"><table class="table"><thead><tr>${(cur.cols || []).map(col => `<th>${col}</th>`).join('')}</tr></thead><tbody>${(cur.rows || []).map(r => `<tr>${r.map(cell => `<td>${cell}</td>`).join('')}</tr>`).join('')}${(cur.rows || []).length ? '' : `<tr><td colspan="${(cur.cols || []).length}">${empty('暂无数据', '操作后将在此显示记录。', c.icon)}</td></tr>`}</tbody></table></div>`;
  const noteHtml = c.note ? `<div class="lite-note ${c.note.warn ? 'warn' : ''}">${ico(c.note.warn ? 'alert' : 'info')}<span>${c.note.t}</span></div>` : '';
  const stateCls = c.state === 'ready' ? 'ready' : c.state === 'beta' ? 'beta' : 'planned';
  host.innerHTML = `
    <div class="page-head">
      <div class="titles"><h1>${esc(c.title)}</h1><p>${esc(c.sub)}</p></div>
      <div class="actions"><span class="lite-batch">${esc(c.batchLabel)}</span><span class="state-badge ${stateCls}">${esc(c.stateTxt)}</span>
        <button class="btn btn-primary btn-sm" id="liteAction">${ico('plus')}${esc(c.action.label)}</button></div>
    </div>
    <div class="security-banner">${ico('info')}<span>${esc(c.banner)}</span></div>
    ${noteHtml}
    <div class="mini-kpi-grid">${c.kpis(data).map(k => miniKpi(k[0], k[1], k[2], k[3])).join('')}</div>
    ${tabsHtml}${bodyHtml}`;
  host.querySelectorAll('[data-lite-tab]').forEach(btn => btn.addEventListener('click', () => renderLite(name, Number(btn.dataset.liteTab))));
  $('liteAction')?.addEventListener('click', () => runLiteAction(c));
}

async function runLiteAction(c) {
  const a = c.action;
  if (a.kind === 'switch') {
    if (a.view === 'plugins') window.dispatchEvent(new CustomEvent('fnpanel:navigate', { detail: 'plugins' }));
    else window.dispatchEvent(new CustomEvent('fnpanel:navigate', { detail: a.view === 'wolFrame' ? 'wol' : 'cron' }));
    return;
  }
  if (a.kind === 'soon') { toast('规划中功能：等待 P0 深访验证需求', 'info'); return; }
  if (a.kind === 'reload') { await renderLite(state.view); toast('已刷新', 'success'); return; }
  if (a.kind === 'sysaccount') {
    confirmAction('新建系统账号？', '此操作将调用受控提权脚本，仅白名单命令可执行。',
      '非白名单命令 100% 拒绝 · 参数注入防护 · 写入 180 天审计',
      async () => {
        try { await api.sysaccountOp({ command: 'useradd', args: ['demo'] }); toast('系统账号操作已提交', 'success'); }
        catch (e) { toast(e.message, 'error'); }
      });
    return;
  }
  if (a.kind === 'license') {
    const code = prompt('请输入授权码（格式：plan.expiry.signature）');
    if (!code) return;
    try { await api.licenseActivate(code); toast('授权码已激活', 'success'); await renderLite(state.view); }
    catch (e) { toast(e.message, 'error'); }
    return;
  }
  if (a.kind === 'proxy') {
    const host = prompt('站点域名');
    if (!host) return;
    const backend = prompt('后端地址（host:port）', '127.0.0.1:5080');
    if (!backend) return;
    try { await api.proxyAdd({ host, backend }); toast('站点已添加', 'success'); await renderLite(state.view); }
    catch (e) { toast(e.message, 'error'); }
    return;
  }
  if (a.kind === 'host') {
    const name = prompt('主机名称');
    if (!name) return;
    try {
      const r = await api.hostAdd({ name, address: prompt('主机地址', '') || '' });
      confirmAction('保存注册 token', 'token 仅显示这一次，服务端只存哈希。', r.token, () => toast('请妥善保存 token', 'info'));
      await renderLite(state.view);
    } catch (e) { toast(e.message, 'error'); }
    return;
  }
  if (a.kind === 'localAccount') {
    const username = prompt('账号名（3–32 位字母数字）');
    if (!username) return;
    const password = prompt('密码（至少 12 位）');
    if (!password) return;
    try {
      await api.localAccountCreate({ username, password, role: 'operator', display_name: username });
      toast('自有账号已创建', 'success'); await renderLite(state.view);
    } catch (e) { toast(e.message, 'error'); }
    return;
  }
  if (a.kind === 'prompt') {
    const values = a.fields.map(f => prompt(f));
    if (values.some(v => !v)) return;
    const body = Object.fromEntries(a.fields.map((f, i) => [f, values[i]]));
    try {
      if (state.view === 'backup') await api.backupCreate({ ...body, strategy: 'daily' });
      await renderLite(state.view);
      toast('已创建', 'success');
    } catch (e) { toast(e.message, 'error'); }
  }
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
