// host bridge SDK：微应用通过 postMessage 与主程序通信，不共享业务代码
(function () {
  let hostOrigin = '*';
  let apiBase = '/api/';
  const pending = new Map();
  let seq = 0;

  function send(type, payload = {}) {
    const id = ++seq;
    window.parent.postMessage({ __fnpanel: true, type, id, payload }, hostOrigin);
    return id;
  }

  function applyTheme(tokens) {
    if (!tokens) return;
    const root = document.documentElement;
    Object.entries(tokens).forEach(([k, v]) => root.style.setProperty(k, v));
    root.dataset.theme = tokens['--theme'] || 'dark';
  }

  window.addEventListener('message', e => {
    const d = e.data;
    if (!d || !d.__fnpanel) return;
    if (d.type === 'theme') { applyTheme(d.payload); if (d.apiBase) apiBase = d.apiBase; }
    if (d.type === 'confirmResult' && pending.has(d.id)) {
      pending.get(d.id)(d.payload.ok);
      pending.delete(d.id);
    }
  });

  let readySent = 0;
  window.fnPanelBridge = {
    ready() {
      // host 可能尚未绑定监听，重试若干次直到收到主题令牌
      send('ready');
      readySent = 0;
      const timer = setInterval(() => {
        readySent++;
        send('ready');
        if (readySent >= 8 || document.documentElement.style.getPropertyValue('--text-1')) clearInterval(timer);
      }, 400);
    },
    toast(msg, type) { send('toast', { msg, type }); },
    api(path) { return apiBase + path.replace(/^\//, ''); },
    get apiBase() { return apiBase; },
    confirm(title, desc) {
      return new Promise(resolve => {
        const id = send('confirm', { title, desc });
        pending.set(id, resolve);
      });
    },
  };
})();
