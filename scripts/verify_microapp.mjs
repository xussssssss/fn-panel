// 验证 Docker 微应用：iframe 加载、容器渲染、bridge 主题继承、启停确认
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
  await page.click('.nav-item[data-view="docker"]');
  await page.waitForTimeout(1200);
  const frame = page.frameLocator('#dockerFrame');
  check('iframe 加载微应用', await frame.locator('#ctBody tr').count() >= 1);
  check('容器列表渲染', (await frame.locator('#ctBody tr').count()) === 6);
  const running = await frame.locator('#kRunning').innerText();
  check('运行中运行数正确', running.includes('5 / 6'), running);

  // bridge 主题继承：微应用根元素的 --text-1 应被 host 注入
  const themed = await frame.locator('html').evaluate(el => el.style.getPropertyValue('--text-1'));
  check('主题令牌经 postMessage 下发', themed.length > 0, themed);

  // 启停确认
  await frame.locator('#ctBody button').first().click();
  await page.waitForTimeout(300);
  check('微应用确认弹窗透传到 host', await page.locator('#confirmModal.show').count() === 1);
  await page.keyboard.press('Escape');
  check('零页面错误', errors.length === 0, errors.slice(0, 2).join(' | '));
} catch (e) {
  check('验证流程异常', false, e.message);
} finally { await browser.close(); }
const passed = results.filter(Boolean).length;
console.log('='.repeat(60));
console.log(`结果: ${passed}/${results.length} 通过`);
process.exit(passed === results.length ? 0 : 1);
