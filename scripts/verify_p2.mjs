// 验证 P2 三个微应用：定时任务 / WOL / 网络信息
// iframe 加载、数据渲染、bridge 主题继承、写操作确认、零页面错误
import { chromium } from 'playwright';
const BASE = process.env.FNPANEL_BASE || 'http://127.0.0.1:8090';
const results = [];
const check = (n, ok, d = '') => { results.push(ok); console.log(`  [${ok ? 'PASS' : 'FAIL'}] ${n}${d && !ok ? ' — ' + d : ''}`); };

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on('pageerror', e => errors.push(e.message));
try {
  await page.goto(`${BASE}/shell/`, { waitUntil: 'networkidle' });

  // ---- Cron ----
  await page.click('.nav-item[data-view="cron"]');
  await page.waitForTimeout(1200);
  const cron = page.frameLocator('#cronFrame');
  const cronRows = await cron.locator('#jobBody tr').count();
  check('定时任务 iframe 加载', cronRows >= 1, `rows=${cronRows}`);
  check('定时任务数据渲染', cronRows === 3, `rows=${cronRows}`);
  const cronTheme = await cron.locator('html').evaluate(el => el.style.getPropertyValue('--text-1'));
  check('定时任务主题令牌下发', cronTheme.length > 0, cronTheme);
  await cron.locator('#jobBody button').first().click();
  await page.waitForTimeout(300);
  check('定时任务确认弹窗透传', await page.locator('#confirmModal.show').count() === 1);
  await page.locator('#confirmModal .modal-foot .btn').first().click(); // 取消
  await page.waitForTimeout(200);

  // ---- WOL ----
  await page.click('.nav-item[data-view="wol"]');
  await page.waitForTimeout(1200);
  const wol = page.frameLocator('#wolFrame');
  const wolRows = await wol.locator('#devBody tr').count();
  check('WOL iframe 加载', wolRows >= 1, `rows=${wolRows}`);
  check('WOL 设备列表渲染', wolRows === 3, `rows=${wolRows}`);
  const wolTheme = await wol.locator('html').evaluate(el => el.style.getPropertyValue('--text-1'));
  check('WOL 主题令牌下发', wolTheme.length > 0, wolTheme);
  // 只有离线设备的唤醒按钮可用
  const wakeBtns = await wol.locator('#devBody button:not([disabled])').count();
  check('WOL 仅离线设备可唤醒', wakeBtns === 2, `enabled=${wakeBtns}`);

  // ---- Network ----
  await page.click('.nav-item[data-view="network"]');
  await page.waitForTimeout(1200);
  const net = page.frameLocator('#networkFrame');
  const netRows = await net.locator('#ifBody tr').count();
  check('网络信息 iframe 加载', netRows >= 1, `rows=${netRows}`);
  check('网络接口数据渲染', netRows === 3, `rows=${netRows}`);
  const routeRows = await net.locator('#routeBody tr').count();
  check('路由表数据渲染', routeRows === 2, `rows=${routeRows}`);
  const netTheme = await net.locator('html').evaluate(el => el.style.getPropertyValue('--text-1'));
  check('网络信息主题令牌下发', netTheme.length > 0, netTheme);

  // ---- 导航与视图切换 ----
  check('微应用导航项齐全', await page.locator('.nav-item[data-view="cron"], .nav-item[data-view="wol"], .nav-item[data-view="network"]').count() === 3);
  check('视图切换无残留', await page.locator('#view-cron:not(.active)').count() === 1 && await page.locator('#view-network.active').count() === 1);

  check('零页面错误', errors.length === 0, errors.slice(0, 2).join(' | '));
} catch (e) {
  check('验证流程异常', false, e.message);
} finally { await browser.close(); }
const passed = results.filter(Boolean).length;
console.log('='.repeat(60));
console.log(`结果: ${passed}/${results.length} 通过`);
process.exit(passed === results.length ? 0 : 1);
