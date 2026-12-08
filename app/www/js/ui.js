// UI 工具：图标、Toast、模态框、二次确认
export function ico(name, cls = '') {
  return `<svg class="${cls}"><use href="#i-${name}"/></svg>`;
}

export function toast(message, type = 'info') {
  const host = document.querySelector('.toast-host') || (() => {
    const el = document.createElement('div');
    el.className = 'toast-host';
    document.body.appendChild(el);
    return el;
  })();
  const iconMap = { success: 'check', error: 'x', info: 'info' };
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = `<span class="ti">${ico(iconMap[type] || 'info')}</span><span>${escapeHtml(message)}</span>`;
  host.appendChild(el);
  setTimeout(() => {
    el.classList.add('out');
    setTimeout(() => el.remove(), 200);
  }, 3200);
}

export function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

export function openModal(id) {
  document.getElementById(id)?.classList.add('show');
}

export function closeModal(id) {
  document.getElementById(id)?.classList.remove('show');
}

let confirmCallback = null;
export function confirmAction(title, desc, note, callback) {
  confirmCallback = callback;
  document.getElementById('cfTitle').textContent = title;
  document.getElementById('cfDesc').textContent = desc;
  document.getElementById('cfNote').textContent = note;
  openModal('confirmModal');
}

export function initConfirm() {
  document.getElementById('cfOk')?.addEventListener('click', () => {
    closeModal('confirmModal');
    if (confirmCallback) { const cb = confirmCallback; confirmCallback = null; cb(); }
  });
  // 取消按钮（若原型中存在）与背景点击共用关闭逻辑
  document.querySelector('#confirmModal [data-close]')?.addEventListener('click', () => {
    confirmCallback = null;
    closeModal('confirmModal');
  });
  document.querySelectorAll('.backdrop').forEach(bd => {
    bd.addEventListener('click', e => { if (e.target === bd) closeModal(bd.id); });
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') document.querySelectorAll('.backdrop.show').forEach(m => closeModal(m.id));
  });
}
