// Playwright UI 回归验证：业务语义分组 / 39 格矩阵 / 双轨身份 / 隔离区 / 主题 / 折叠 / 零错误
import { chromium } from 'playwright';

const BASE = process.env.FNPANEL_BASE || 'http://127.0.0.1:8090';
const results = [];
function check(name, ok, detail = '') {
  results.push({ name, ok, detail });
  console.log(`  [${ok ? 'PASS' : 'FAIL'}] ${name}${detail && !ok ? ' — ' + detail : ''}`);
}

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on('pageerror', e => errors.push(e.message));
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });

try {
  // v0.6：主程序根路径为零界面引导，界面由 shell 微应用资源提供
  await page.goto(`${BASE}/shell/`, { waitUntil: 'networkidle' });
  await page.waitForTimeout(900);

  check('首页默认资源概览', await page.locator('#view-overview.active').count() === 1);
  check('KPI 渲染真实数据', (await page.locator('#cpuVal').innerText()).includes('%'));
  check('存储卷来自 API', (await page.locator('#view-overview .disk-row').count()) >= 3);
  check('权限矩阵 13 行', await page.locator('#permTable tbody tr').count() === 13);
  check('权限矩阵受限第三态', await page.locator('#permTable .perm-mark.partial').count() >= 1);
  const groupNames = await page.locator('.nav-group-head .nav-text').allInnerTexts();
  check('侧栏按业务语义分为六组', JSON.stringify(groupNames) === JSON.stringify([
    '总览与管理', '运维工具', '身份与安全', '扩展能力', '系统账号', '偏好设置',
  ]), groupNames.join(' / '));
  check('界面无批次与研发状态徽章', await page.locator('.batch-chip, .lite-batch, .state-badge').count() === 0);

  // 核心管理页深度视图
  for (const view of ['services', 'logs', 'plugins', 'docker', 'users', 'settings', 'overview']) {
    await page.click(`.nav-item[data-view="${view}"]`);
    await page.waitForTimeout(150);
    check(`切换到 ${view}`, await page.locator(`#view-${view}.active`).count() === 1);
  }

  // 双轨身份与隔离区
  await page.click('.nav-item[data-view="users"]');
  await page.waitForTimeout(300);
  check('用户列表渲染', (await page.locator('#userBody tr').count()) >= 1);
  check('双轨身份链可见', await page.locator('#identityChain .id-node').count() === 2);
  check('角色徽章存在', (await page.locator('#userBody .role-badge').count()) >= 1);
  await page.click('.nav-item[data-view="plugins"]');
  await page.waitForTimeout(300);
  check('插件安全边界提示', (await page.locator('#securityNotice').innerText()).includes('强制签名'));
  check('隔离区渲染未签名包', (await page.locator('#quarantineList .quarantine-row').count()) >= 1);

  // 扩展功能页共用 #view-lite + 功能说明条
  for (const view of ['files', 'backup', 'localauth', 'fplugin', 'proxy', 'ssl', 'hosts', 'billing', 'linux', 'sysaccount']) {
    await page.click(`.nav-item[data-view="${view}"]`);
    await page.waitForTimeout(220);
    check(`功能页 ${view}`, await page.locator('#view-lite.active').count() === 1
      && await page.locator('#view-lite .feature-banner').count() === 1
      && await page.locator('#view-lite .mini-kpi').count() === 4);
  }
  const pageText = await page.locator('body').innerText();
  check('界面无内部交付术语', !/批次\s*[1-5]|灰度中|规划中功能|待安全评审|P0 深访|原型演示/.test(pageText));
  await page.click('.nav-item[data-view="overview"]');

  // 主题切换
  await page.click('#themeBtn');
  await page.waitForTimeout(150);
  check('主题切换到 light', await page.locator('html').getAttribute('data-theme') === 'light');
  await page.click('#themeBtn');
  await page.waitForTimeout(150);
  check('主题切回 dark', await page.locator('html').getAttribute('data-theme') === 'dark');

  // 侧栏折叠
  await page.click('#collapseBtn');
  await page.waitForTimeout(350);
  check('侧栏折叠到 72px', await page.locator('.app.side-collapsed').count() === 1);
  await page.click('#collapseBtn');
  await page.waitForTimeout(350);
  check('侧栏展开', await page.locator('.app.side-collapsed').count() === 0);

  // 服务二次确认
  await page.click('.nav-item[data-view="services"]');
  await page.waitForTimeout(300);
  await page.click('#svcBody .switch');
  await page.waitForTimeout(150);
  check('服务启停弹确认框', await page.locator('#confirmModal.show').count() === 1);
  await page.click('#confirmModal [data-close]').catch(() => {});
  await page.keyboard.press('Escape');

  // 日志筛选
  await page.click('.nav-item[data-view="logs"]');
  await page.waitForTimeout(300);
  const before = await page.locator('#logLines .log-line').count();
  await page.click('#logLevels button[data-l="ERROR"]');
  await page.waitForTimeout(250);
  const after = await page.locator('#logLines .log-line').count();
  check('日志级别筛选生效', after > 0 && after <= before, `${before} -> ${after}`);

  check('零页面错误', errors.length === 0, errors.slice(0, 3).join(' | '));
} catch (e) {
  check('验证流程异常', false, e.message);
} finally {
  await browser.close();
}

const passed = results.filter(r => r.ok).length;
console.log('='.repeat(60));
console.log(`结果: ${passed}/${results.length} 通过`);
process.exit(passed === results.length ? 0 : 1);
