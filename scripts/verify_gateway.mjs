// 验证 fnOS 统一网关模式：所有页面/资源/API 在 /app/fnpanel 前缀下可用
import { chromium } from 'playwright';

const BASE = 'http://127.0.0.1:8090';
const PREFIX = '/app/fnpanel';
const results = [];
const check = (name, ok, detail = '') => {
  results.push({ name, ok, detail });
  console.log(`  [${ok ? 'PASS' : 'FAIL'}] ${name}${detail ? ' — ' + detail : ''}`);
};

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage();
const pageErrors = [];
page.on('pageerror', e => pageErrors.push(String(e)));
page.on('console', m => { if (m.type() === 'error') pageErrors.push(m.text()); });

try {
  // 0. v0.6：主程序根路径为零界面引导（网关前缀下同样生效）
  const rootResp = await fetch(`${BASE}${PREFIX}/`, { redirect: 'manual' });
  const rootText = await rootResp.text();
  check('根路径零界面引导', rootResp.status === 200 && rootText.includes('fnpanel microapp add'));
  check('根路径不含 HTML', !rootText.includes('<html'));

  // 1. shell 微应用资源经网关前缀打开，base 标签指向网关路径
  const resp = await page.goto(`${BASE}${PREFIX}/shell/`, { waitUntil: 'networkidle' });
  check('网关 shell 资源 HTTP 200', resp?.status() === 200);
  const base = await page.locator('base').getAttribute('href');
  check('base 指向网关前缀', base === `${PREFIX}/`, `base=${base}`);

  // 2. 会话 API 经网关前缀可用（证明前端相对路径解析正确、后端剥离前缀正确）
  const session = await page.evaluate(() => fetch('api/session').then(r => r.json()));
  check('网关会话 API 返回用户', session?.user?.role === 'admin', `role=${session?.user?.role}`);

  // 3. 资源概览有真实渲染数据（KPI 非占位）
  await page.waitForTimeout(600);
  const cpu = await page.locator('#cpuVal').first().textContent().catch(() => null);
  check('概览指标已渲染', !!cpu && cpu.trim() !== '—', `cpu=${cpu}`);

  // 4. 视图切换正常
  await page.click('.nav-item[data-view="services"]');
  check('切到服务管理', await page.locator('#view-services').evaluate(el => el.classList.contains('active')));
  await page.click('.nav-item[data-view="users"]');
  await page.locator('#userScope button[data-s="all"]').click(); // 消除 localStorage 中 self scope 干扰
  await page.waitForTimeout(600); // 用户数据按需异步加载
  const userRows = await page.locator('#userBody tr').count();
  const apiUserCount = await page.evaluate(() => fetch('api/users').then(r => r.json()).then(d => d.users?.length ?? -1));
  check('用户表行数与 API 数据一致', userRows === apiUserCount && userRows > 0, `rows=${userRows}, api=${apiUserCount}`);

  // 5. 微应用 iframe 在网关前缀下加载并渲染容器
  await page.click('.nav-item[data-view="docker"]');
  await page.waitForTimeout(700);
  const frame = page.frameLocator('#dockerFrame');
  const rowCount = await frame.locator('#ctBody tr').count();
  check('微应用在网关前缀下渲染容器', rowCount > 0, `rows=${rowCount}`);
  const apiBase = await frame.locator('html').evaluate(() => window.fnPanelBridge?.apiBase || 'n/a');
  check('微应用收到网关 apiBase', String(apiBase).startsWith(PREFIX), `apiBase=${apiBase}`);

  check('零页面错误', pageErrors.length === 0, pageErrors.slice(0, 2).join(' | '));
} catch (e) {
  check('验证流程异常', false, String(e).slice(0, 200));
} finally {
  await browser.close();
}

const passed = results.filter(r => r.ok).length;
console.log(`\n结果: ${passed}/${results.length} 通过`);
process.exit(passed === results.length ? 0 : 1);
