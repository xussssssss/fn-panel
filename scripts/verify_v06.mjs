// v0.6 回归：零界面根路径降级 + Web 生命周期 API + CLI 同源。
// 通过 FNPANEL_BASE 指向已启动的测试实例；脚本自身不改服务状态之外的文件。
const BASE = process.env.FNPANEL_BASE || 'http://127.0.0.1:8090';
let pass = 0, fail = 0;
const check = (name, ok) => { ok ? pass++ : fail++; console.log(`  [${ok ? 'PASS' : 'FAIL'}] ${name}`); };

async function fetchText(path, opts = {}) {
  const res = await fetch(`${BASE}${path}`, { redirect: 'manual', ...opts });
  return { status: res.status, body: await res.text(), location: res.headers.get('location') };
}

async function main() {
  console.log('=== v0.6 零界面内核回归 ===');
  // 1. 未装 shell：根路径返回纯文本引导，不含 HTML
  const root = await fetchText('/');
  check('未装 shell -> 200 引导', root.status === 200);
  check('引导含 CLI 命令', root.body.includes('fnpanel microapp add'));
  check('根路径不返回 HTML', !root.body.includes('<html') && !root.body.includes('<base'));

  // 2. shell 资源入口仍可访问（界面在微应用里）
  const shell = await fetchText('/shell/');
  check('shell 微应用资源可访问', shell.status === 200 && shell.body.includes('<html'));
  check('shell 资源注入 base', shell.body.includes('<base href='));

  // 3. 生命周期 API 与 CLI 同源
  const list = await fetchText('/api/microapps');
  check('生命周期列表 API 可读', list.status === 200 && 'apps' in JSON.parse(list.body));

  // 4. Web 侧 viewer 不得删除（39 格矩阵）
  const session = JSON.parse((await fetchText('/api/session')).body);
  check('权限矩阵 39 格', session.permissions.total === 39);
  check('plugin.delete 权限点存在',
    session.permissions.permissions.some(p => p.key === 'plugin.delete'));

  console.log(`\n结果: ${pass}/${pass + fail} 通过`);
  process.exit(fail === 0 ? 0 : 1);
}
main().catch(err => { console.error(err); process.exit(1); });
